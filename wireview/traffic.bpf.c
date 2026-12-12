#include <linux/bpf.h>

#define SEC(name) __attribute__((section(name), used))
#define MAP_UINT(name, value) int (*name)[value]
#define MAP_TYPE(name, type) type *name
#define INLINE __attribute__((always_inline)) inline

/* Minimal CO-RE field declarations, relocated against the running kernel. */
#pragma clang attribute push (__attribute__((preserve_access_index)), apply_to = record)
struct super_block { __u32 s_dev; };
struct inode { unsigned long i_ino; struct super_block *i_sb; };
struct file { struct inode *f_inode; };
struct mm_struct { struct file *exe_file; };
struct task_struct { struct mm_struct *mm; };
#pragma clang attribute pop

struct application { __u64 inode; __u32 device; __u32 uid; };
struct counters { __u64 rx; __u64 tx; char name[16]; };
struct peer {
    struct application app;
    __u8 address[16];
    __u16 port;
    __u8 family;
    __u8 protocol;
    __u32 padding;
};
struct peer_bytes { __u64 rx; __u64 tx; __u64 created; };

struct {
    MAP_UINT(type, BPF_MAP_TYPE_HASH);
    MAP_UINT(max_entries, 131072);
    MAP_TYPE(key, __u64);
    MAP_TYPE(value, struct application);
} owners SEC(".maps");

struct {
    MAP_UINT(type, BPF_MAP_TYPE_HASH);
    MAP_UINT(max_entries, 16384);
    MAP_TYPE(key, struct application);
    MAP_TYPE(value, struct counters);
} totals SEC(".maps");

struct {
    MAP_UINT(type, BPF_MAP_TYPE_LRU_HASH);
    MAP_UINT(max_entries, 8192);
    MAP_TYPE(key, struct peer);
    MAP_TYPE(value, struct peer_bytes);
} peers SEC(".maps");

struct {
    MAP_UINT(type, BPF_MAP_TYPE_HASH);
    MAP_UINT(max_entries, 4096);
    MAP_TYPE(key, struct application);
    MAP_TYPE(value, __u32);
} denied SEC(".maps");

struct {
    MAP_UINT(type, BPF_MAP_TYPE_ARRAY);
    MAP_UINT(max_entries, 1);
    MAP_TYPE(key, __u32);
    MAP_TYPE(value, __u64);
} lost SEC(".maps");

static void *(*lookup)(void *, const void *) = (void *)BPF_FUNC_map_lookup_elem;
static long (*update)(void *, const void *, const void *, __u64) = (void *)BPF_FUNC_map_update_elem;
static long (*remove_key)(void *, const void *) = (void *)BPF_FUNC_map_delete_elem;
static __u64 (*cookie)(void *) = (void *)BPF_FUNC_get_socket_cookie;
static __u64 (*uid_gid)(void) = (void *)BPF_FUNC_get_current_uid_gid;
static void *(*current_task)(void) = (void *)BPF_FUNC_get_current_task_btf;
static long (*read_kernel)(void *, __u32, const void *) = (void *)BPF_FUNC_probe_read_kernel;
static long (*comm)(void *, __u32) = (void *)BPF_FUNC_get_current_comm;
static long (*packet_bytes)(const void *, __u32, void *, __u32) = (void *)BPF_FUNC_skb_load_bytes;
static __u64 (*monotonic_ns)(void) = (void *)BPF_FUNC_ktime_get_ns;
#define READ(dst, src, field) read_kernel(&(dst), sizeof(dst), &((src)->field))

static INLINE void record_loss(void)
{
    __u32 index = 0;
    __u64 *counter = lookup(&lost, &index);
    if (counter)
        __sync_fetch_and_add(counter, 1);
}

static INLINE void remember(__u64 id)
{
    struct task_struct *task = current_task();
    struct mm_struct *mm = 0;
    struct file *file = 0;
    struct inode *inode = 0;
    struct super_block *super = 0;
    struct application app = {};
    struct counters fresh = {};

    if (!id || READ(mm, task, mm) || !mm ||
        READ(file, mm, exe_file) || !file ||
        READ(inode, file, f_inode) || !inode ||
        READ(super, inode, i_sb) || !super ||
        READ(app.inode, inode, i_ino) || READ(app.device, super, s_dev))
        return;
    app.uid = (__u32)uid_gid();
    if (update(&owners, &id, &app, BPF_ANY))
        record_loss();
    if (!lookup(&totals, &app)) {
        comm(fresh.name, sizeof(fresh.name));
        update(&totals, &app, &fresh, BPF_NOEXIST);
    }
}

SEC("cgroup/sock_create")
int socket_created(struct bpf_sock *socket)
{
    remember(cookie(socket));
    return 1;
}

SEC("cgroup/sock_release")
int socket_released(struct bpf_sock *socket)
{
    __u64 id = cookie(socket);
    remove_key(&owners, &id);
    return 1;
}

/* Ubuntu 26.04's inet_csk_accept has two arguments. */
SEC("fexit/inet_csk_accept")
int socket_accepted(__u64 *ctx)
{
    if (ctx[2])
        remember(cookie((void *)ctx[2]));
    return 0;
}

static INLINE void record_peer(struct __sk_buff *skb, struct application app, int outgoing)
{
    struct peer peer = { .app = app };
    struct peer_bytes *bytes;
    __u8 header[40];
    __u8 version;
    __u32 transport;
    __u16 port;
    int ports_available = 1;

    if (packet_bytes(skb, 0, &version, 1))
        return;
    peer.family = version >> 4;
    if (peer.family == 4) {
        if (packet_bytes(skb, 0, header, 20))
            return;
        if (outgoing)
            __builtin_memcpy(peer.address, header + 16, 4);
        else
            __builtin_memcpy(peer.address, header + 12, 4);
        peer.protocol = header[9];
        transport = (header[0] & 15) * 4;
        ports_available = transport >= 20 && !(header[6] & 31) && !header[7];
    } else if (peer.family == 6) {
        if (packet_bytes(skb, 0, header, 40))
            return;
        if (outgoing)
            __builtin_memcpy(peer.address, header + 24, 16);
        else
            __builtin_memcpy(peer.address, header + 8, 16);
        peer.protocol = header[6];
        transport = 40;
    } else {
        return;
    }
    if (ports_available && (peer.protocol == 6 || peer.protocol == 17) &&
        !packet_bytes(skb, transport + (outgoing ? 2 : 0), &port, sizeof(port)))
        peer.port = __builtin_bswap16(port);
    bytes = lookup(&peers, &peer);
    if (!bytes) {
        struct peer_bytes fresh = { .created = monotonic_ns() };
        update(&peers, &peer, &fresh, BPF_NOEXIST);
        bytes = lookup(&peers, &peer);
    }
    if (bytes) {
        if (outgoing)
            __sync_fetch_and_add(&bytes->tx, skb->len);
        else
            __sync_fetch_and_add(&bytes->rx, skb->len);
    }
}

static INLINE int packet(struct __sk_buff *skb, int outgoing)
{
    struct application unknown = {};
    struct application app = {};
    struct counters fresh = {};
    __u64 id = cookie(skb);
    struct application *owner = lookup(&owners, &id);
    struct counters *counter;

    if (owner)
        app = *owner;
    if (app.inode && lookup(&denied, &app))
        return 0;

    /* Keep localhost transfers out of network usage. */
    if (skb->ifindex == 1)
        return 1;

    record_peer(skb, app, outgoing);

    counter = lookup(&totals, &app);
    if (!counter) {
        update(&totals, &app, &fresh, BPF_NOEXIST);
        counter = lookup(&totals, &app);
    }
    if (!counter) {
        record_loss();
        counter = lookup(&totals, &unknown);
    }
    if (counter) {
        if (outgoing)
            __sync_fetch_and_add(&counter->tx, skb->len);
        else
            __sync_fetch_and_add(&counter->rx, skb->len);
    }
    return 1;
}

SEC("cgroup_skb/ingress")
int traffic_in(struct __sk_buff *skb) { return packet(skb, 0); }

SEC("cgroup_skb/egress")
int traffic_out(struct __sk_buff *skb) { return packet(skb, 1); }

char LICENSE[] SEC("license") = "GPL";
