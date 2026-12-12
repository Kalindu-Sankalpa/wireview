"""Linux byte counters, socket attribution and packet filtering."""
from collections import defaultdict
import ctypes as C
import errno
import logging
import os
from pathlib import Path
import socket
import struct

APP = struct.Struct("=QII")
COUNTERS = struct.Struct("=QQ16s")
PEER = struct.Struct("=16s16sHBBI")
PEER_BYTES = struct.Struct("=QQQ")
U64 = struct.Struct("=Q")
U32 = struct.Struct("=I")
PIN = Path("/sys/fs/bpf/wireview-v2")
MAPS = ("owners", "totals", "denied", "lost", "peers")
CGROUP_PROGRAMS = ("socket_created", "socket_released", "traffic_in", "traffic_out")
PROGRAMS = (*CGROUP_PROGRAMS, "socket_accepted")
UNKNOWN = bytes(APP.size)
LOG = logging.getLogger(__name__)


def application_key(stat, uid):
    device = (os.major(stat.st_dev) << 20) | os.minor(stat.st_dev)
    return APP.pack(stat.st_ino, device, uid)


def stable_path(path):
    parts = path.split("/")
    if len(parts) > 4 and parts[1] == "snap" and parts[3].isdigit():
        parts[3] = "current"
    return "/".join(parts)


def process_inventory():
    identities, sockets, running = {}, defaultdict(set), set()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            uid = int(next(line for line in (proc / "status").read_text().splitlines()
                           if line.startswith("Uid:")).split()[1])
            binary = proc / "exe"
            path = os.readlink(binary)
            key = application_key(binary.stat(), uid)
            if os.readlink(binary) != path or not path.startswith("/"):
                continue
            running.add(key)
            if not path.endswith(" (deleted)"):
                identities[key] = (uid, stable_path(path))
            for fd in (proc / "fd").iterdir():
                try:
                    link = os.readlink(fd)
                    if link.startswith("socket:[") and link.endswith("]"):
                        sockets[int(link[8:-1])].add(key)
                except (OSError, ValueError):
                    continue
        except (OSError, ValueError, StopIteration, UnicodeError):
            continue
    return identities, sockets, running


def diagnosed_sockets():
    """Yield the socket inode and cookie from NETLINK_SOCK_DIAG."""
    header = struct.Struct("=IHHII")
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 4) as netlink:
        netlink.settimeout(1)
        netlink.bind((0, 0))
        for seq, (family, protocol) in enumerate(
            ((f, p) for f in (socket.AF_INET, socket.AF_INET6)
             for p in (socket.IPPROTO_TCP, socket.IPPROTO_UDP)), 1
        ):
            request = struct.pack("=BBBBI", family, protocol, 0, 0, 0xffffffff)
            request += bytes(40) + b"\xff" * 8
            netlink.sendto(header.pack(16 + len(request), 20, 0x301, seq, 0) + request,
                           (0, 0))
            finished = False
            while not finished:
                data = netlink.recv(1 << 20)
                offset = 0
                while offset + header.size <= len(data):
                    length, kind, flags, sequence, _ = header.unpack_from(data, offset)
                    if length < header.size or offset + length > len(data):
                        raise OSError("Incomplete socket inventory response")
                    body = data[offset + 16:offset + length]
                    offset += (length + 3) & ~3
                    if sequence != seq:
                        continue
                    if kind == 3:
                        if flags & 16:
                            raise OSError("Interrupted socket inventory")
                        finished = True
                        break
                    if kind == 2:
                        code, = struct.unpack_from("=i", body)
                        if code:
                            raise OSError(-code, os.strerror(-code))
                        continue
                    if kind == 20 and len(body) >= 72:
                        inode, = U32.unpack_from(body, 68)
                        identifier = body[44:52]
                        if inode and identifier != b"\xff" * 8:
                            yield inode, identifier


def libbpf():
    library = C.CDLL("libbpf.so.1", use_errno=True)
    ptr, integer, string = C.c_void_p, C.c_int, C.c_char_p
    signatures = {
        "libbpf_get_error": (C.c_long, ptr),
        "bpf_object__open_file": (ptr, string, ptr),
        "bpf_object__load": (integer, ptr),
        "bpf_object__close": (None, ptr),
        "bpf_object__find_map_by_name": (ptr, ptr, string),
        "bpf_object__find_program_by_name": (ptr, ptr, string),
        "bpf_map__pin": (integer, ptr, string),
        "bpf_obj_get": (integer, string),
        "bpf_program__attach": (ptr, ptr),
        "bpf_program__attach_cgroup": (ptr, ptr, integer),
        "bpf_link__pin": (integer, ptr, string),
        "bpf_link__destroy": (integer, ptr),
        "bpf_map_get_next_key": (integer, integer, ptr, ptr),
        "bpf_map_lookup_elem": (integer, integer, ptr, ptr),
        "bpf_map_update_elem": (integer, integer, ptr, ptr, C.c_uint64),
        "bpf_map_delete_elem": (integer, integer, ptr),
    }
    for name, (result, *args) in signatures.items():
        function = getattr(library, name)
        function.restype, function.argtypes = result, args
    return library


def checked(result, operation):
    if result < 0:
        code = C.get_errno() if result == -1 else -result
        raise OSError(code or errno.EIO, operation)
    return result


class Kernel:
    def __init__(self, object_file, pin=PIN, cgroup="/sys/fs/cgroup"):
        self.bpf = libbpf()
        self.pin = Path(pin)
        self.fds = {}
        self.identities = {}
        self.running = set()
        self.previous = {}
        self.loss = 0
        self.identity_warning = None
        paths = [self.pin / n for n in (*MAPS, *PROGRAMS)]
        if not all(path.exists() for path in paths):
            if any(path.exists() for path in paths):
                # An incomplete installation has no confirmed active policy.
                self.detach(self.pin)
            self.attach(object_file, cgroup)
        try:
            for name in MAPS:
                self.fds[name] = checked(self.bpf.bpf_obj_get(os.fsencode(self.pin / name)),
                                         f"Open eBPF map {name}")
            self.seed()
            self.previous, self.loss, _ = self.snapshot()
            self.previous_peers = self.peer_snapshot()
        except BaseException:
            self.close()
            raise

    def pointer(self, value, operation):
        error = self.bpf.libbpf_get_error(value)
        if not value or error:
            raise OSError(-error or C.get_errno() or errno.EIO, operation)
        return value

    def attach(self, object_file, cgroup):
        self.pin.mkdir(mode=0o700, exist_ok=True)
        obj = None
        links = []
        try:
            obj = self.pointer(self.bpf.bpf_object__open_file(os.fsencode(object_file), None),
                               "Open collector object")
            checked(self.bpf.bpf_object__load(obj), "Load eBPF collector")
            for name in MAPS:
                bpf_map = self.pointer(self.bpf.bpf_object__find_map_by_name(obj, name.encode()),
                                       f"Find map {name}")
                checked(self.bpf.bpf_map__pin(bpf_map, os.fsencode(self.pin / name)),
                        f"Pin map {name}")
            fd = os.open(cgroup, os.O_RDONLY | os.O_DIRECTORY)
            try:
                for name in PROGRAMS:
                    prog = self.pointer(
                        self.bpf.bpf_object__find_program_by_name(obj, name.encode()),
                        f"Find program {name}")
                    link = (self.bpf.bpf_program__attach_cgroup(prog, fd)
                            if name in CGROUP_PROGRAMS else self.bpf.bpf_program__attach(prog))
                    link = self.pointer(link, f"Attach {name}")
                    links.append(link)
                    checked(self.bpf.bpf_link__pin(link, os.fsencode(self.pin / name)),
                            f"Pin link {name}")
            finally:
                os.close(fd)
        except BaseException:
            self.detach(self.pin)
            raise
        finally:
            for link in links:
                self.bpf.bpf_link__destroy(link)
            if obj:
                self.bpf.bpf_object__close(obj)

    @staticmethod
    def detach(pin=PIN):
        pin = Path(pin)
        for name in (*PROGRAMS, *MAPS):
            (pin / name).unlink(missing_ok=True)
        if pin.exists():
            pin.rmdir()

    def close(self):
        for fd in self.fds.values():
            os.close(fd)
        self.fds.clear()

    def lookup(self, name, key, size):
        buf = C.create_string_buffer(size)
        result = self.bpf.bpf_map_lookup_elem(self.fds[name], key, buf)
        if result and C.get_errno() == errno.ENOENT:
            return None
        checked(result, f"Read {name}")
        return buf.raw

    def update(self, name, key, value, flags=0):
        result = self.bpf.bpf_map_update_elem(self.fds[name], key, value, flags)
        if flags == 1 and result and C.get_errno() == errno.EEXIST:
            return
        checked(result, f"Update {name}")

    def delete(self, name, key):
        result = self.bpf.bpf_map_delete_elem(self.fds[name], key)
        if not result or C.get_errno() == errno.ENOENT:
            return
        checked(result, f"Delete from {name}")

    def keys(self, name, size, limit):
        previous = None
        buf = C.create_string_buffer(size)
        for _ in range(limit + 1):
            result = self.bpf.bpf_map_get_next_key(self.fds[name], previous, buf)
            if result and C.get_errno() == errno.ENOENT:
                return
            checked(result, f"Enumerate {name}")
            previous = buf.raw
            yield previous
        raise OSError(f"{name} could not be enumerated consistently")

    def seed(self):
        identities, sockets, self.running = process_inventory()
        self.identities.update(identities)
        try:
            for inode, cookie in diagnosed_sockets():
                owners = sockets.get(inode)
                if owners and len(owners) == 1:
                    self.update("owners", cookie, next(iter(owners)), 1)
            self.identity_warning = None
        except OSError as e:
            self.identity_warning = f"Socket inventory incomplete: {e}"
            LOG.warning("%s", self.identity_warning)

    def snapshot(self):
        totals = {}
        names = {}
        for key in self.keys("totals", APP.size, 16384):
            raw = self.lookup("totals", key, COUNTERS.size)
            if raw is not None:
                rx, tx, name = COUNTERS.unpack(raw)
                totals[key] = rx, tx
                names[key] = name.split(b"\0", 1)[0].decode("utf-8", "replace")
        counter = self.lookup("lost", U32.pack(0), U64.size)
        return totals, U64.unpack(counter)[0], names

    def sample(self):
        totals, loss, names = self.snapshot()
        delta = {key: (max(0, rx - self.previous.get(key, (0, 0))[0]),
                       max(0, tx - self.previous.get(key, (0, 0))[1]))
                 for key, (rx, tx) in totals.items()}
        dropped = loss - self.loss
        self.previous, self.loss = totals, loss
        return delta, names, dropped

    def peer_snapshot(self):
        observed = {}
        for key in self.keys("peers", PEER.size, 8192):
            value = self.lookup("peers", key, PEER_BYTES.size)
            if value:
                observed[key] = PEER_BYTES.unpack(value)
        return observed

    def sample_peers(self):
        observed = self.peer_snapshot()
        result = []
        for key, (rx, tx, created) in observed.items():
            old_rx, old_tx, old_created = self.previous_peers.get(key, (0, 0, 0))
            if created != old_created:
                old_rx = old_tx = 0
            if rx > old_rx or tx > old_tx:
                app, raw_address, port, family, protocol, _ = PEER.unpack(key)
                addr = socket.inet_ntop(socket.AF_INET if family == 4 else socket.AF_INET6,
                                        raw_address[:4] if family == 4 else raw_address)
                result.append((app, addr, port, protocol, max(0, rx - old_rx), max(0, tx - old_tx)))
        self.previous_peers = observed
        return result

    def desired_keys(self, uid, paths):
        trusted_paths = set(paths)
        keys = {key for key, identity in self.identities.items()
                if key in self.running and identity[0] == uid and identity[1] in trusted_paths}
        for path in trusted_paths:
            try:
                keys.add(application_key(os.stat(path), uid))
            except OSError:
                pass
        return keys

    def apply_rules(self, uid, paths):
        wanted = self.desired_keys(uid, paths)
        present = set(self.keys("denied", APP.size, 4096))
        for key in sorted(wanted - present):
            self.update("denied", key, U32.pack(1))
        for key in sorted(present - wanted):
            self.delete("denied", key)
        return wanted


class LinkCounters:
    """Physical link totals avoid adding the same bytes again on a VPN tunnel."""
    def __init__(self, interfaces=(), sysfs="/sys/class/net"):
        self.paths = Path(sysfs)
        self.interfaces = interfaces
        self.previous = {}
        self.sample()

    def sample(self):
        observed = {}
        for interface in self.paths.iterdir():
            if interface.name == "lo":
                continue
            if self.interfaces:
                if interface.name not in self.interfaces:
                    continue
            elif not (interface / "device").exists():
                continue
            try:
                index = int((interface / "ifindex").read_text())
                rx = int((interface / "statistics/rx_bytes").read_text())
                tx = int((interface / "statistics/tx_bytes").read_text())
                observed[interface.name] = (index, rx, tx)
            except (OSError, ValueError):
                continue
        rx = tx = 0
        for name, (index, received, sent) in observed.items():
            prev = self.previous.get(name)
            if prev and prev[0] == index and prev[1] <= received and prev[2] <= sent:
                rx += received - prev[1]
                tx += sent - prev[2]
        self.previous = observed
        return rx, tx, sorted(observed)
