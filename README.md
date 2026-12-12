<div align="center">
  <img src="wireview/io.wireview.Desktop.svg" alt="Wireview Icon" width="72" height="72" />
  <h1>Wireview</h1>
  <p><strong>Local network monitor, traffic analyzer, and per-application eBPF firewall for Ubuntu</strong></p>
  <p>
    <img src="https://img.shields.io/badge/Platform-Ubuntu%2026.04%20amd64-E95420?style=flat-square&logo=ubuntu&logoColor=white" alt="Ubuntu" />
    <img src="https://img.shields.io/badge/UI-GTK%204%20%2F%20Libadwaita-4A86CF?style=flat-square" alt="GTK4" />
    <img src="https://img.shields.io/badge/Kernel-eBPF%20Socket%20Filter-222222?style=flat-square" alt="eBPF" />
    <img src="https://img.shields.io/badge/Python-3-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3" />
  </p>
</div>

Wireview runs a lightweight system service that continuously tracks computer-wide link throughput, per-application traffic, and remote endpoints—even when the desktop window is closed. All history, alert rules, and firewall blocks stay strictly on your machine.

---

## Screenshots

| Live Traffic Graph | Destination World Map |
| :---: | :---: |
| ![Wireview Traffic Graph](docs/screenshots/traffic-graph-dark.png) | ![Wireview Destination Map](docs/screenshots/traffic-map-dark.png) |

| Traffic Breakdown | Per-Application Firewall |
| :---: | :---: |
| ![Wireview Breakdown](docs/screenshots/traffic-breakdown-dark.png) | ![Wireview Firewall](docs/screenshots/firewall-dark.png) |

| Applications Usage | Hardware & System Sensors |
| :---: | :---: |
| ![Wireview Applications](docs/screenshots/applications-dark.png) | ![Wireview Hardware](docs/screenshots/hardware-dark.png) |

---

## Key Features

- **Real-Time & Historical Traffic Graph**: Smooth upload/download curves (`5 min` live buffer plus longer ranges), hover sample inspection, LAN vs. WAN split, billing-cycle totals, and a timeline scrubber with a **Now** jump control.
- **Traffic Breakdown**: Ranks applications and destination IPs, groups traffic by protocol/port and country, separates LAN from public Internet endpoints, and lets you filter the entire view down to a single executable.
- **Offline Destination Map**: Visualizes public destination locations as arcs from your configurable origin (defaulting to your system time zone), with scroll-to-zoom, pan, **Recent only** (last 30s), and **Fullscreen** mode (`Esc` to exit). Uses bundled Natural Earth land geometry and DB-IP Country Lite data—no IP addresses ever leave your computer.
- **Per-Application eBPF Firewall**: Inspects observed executables, supports search/sorting/filtering, and enforces persistent socket-level blocks that survive reboots without modifying existing UFW rules.
- **Activity, Devices & Hardware**:
  - **Activity**: Retained log of newly observed applications, allowance notifications, and firewall rule changes.
  - **Devices**: Reads the host ARP/NDP neighbor cache to surface observed local network peers.
  - **Hardware**: Monitors CPU utilization, memory, root disk usage, and available Linux temperature sensors.
- **Monochrome Light & Dark Themes**: Toggle between monochrome light and dark modes from the header/settings with persistent preference storage and smooth tab transitions.

---

## How It Works

```mermaid
flowchart LR
  Kernel["Linux Kernel\n(eBPF Socket Filter + Hardware Link Counters)"] --> Service["wireview.service\n(System Collector & Policy Enforcer)"]
  GeoIP["Offline GeoIP\n(dbip-country-lite.mmdb / GeoLite2)"] --> Service
  Service --> Store["Local SQLite History\n(90-day minute buckets + second buffer)"]
  Service <-->|Unix Socket| UI["Wireview GTK 4 Desktop App"]
  Service -->|Events| Notifier["wireview-notifications\n(Desktop Alert Daemon)"]
```

---

## Quick Try (Demo Mode)

Preview the full desktop interface without installing the system service or compiling eBPF filters:

```sh
/usr/bin/python3 -m wireview.ui --demo
```

Demo mode uses simulated traffic, labeled sample endpoints, and mock firewall toggling. It requires GTK 4 and Python's GI/Cairo bindings (`python3-gi`, `python3-gi-cairo`, `gir1.2-gtk-4.0`).

---

## Build & Install (Ubuntu 26.04 amd64)

Build prerequisites: `make`, `gcc`, `clang` (with BPF target), Linux userspace headers, and `dpkg-deb`.

Build the Debian package as your normal desktop user (so service/user configuration matches your desktop account), then install it:

```sh
make package
sudo apt install ./build/wireview_0.6.2_amd64.deb
wireview
```

- Installing the `.deb` automatically starts and enables `wireview.service`.
- `wireview-notifications` auto-starts on your next graphical login (or run `wireview-notifications` directly in your current terminal session).
- Open **Settings** (gear icon in the title bar) to configure theme, animations, default traffic range, map origin, monthly data allowance & reset day, and notification categories.

---

## Technical Notes

### Traffic Accounting & Firewall Behavior
- **System-wide allowance** reads hardware-backed interface counters (avoiding double-counting VPN tunnels alongside underlying links, and excluding loopback/container-only bridges by default). Override monitored interfaces by setting `WIREVIEW_INTERFACE_ARGS=--interface <name>` in `/etc/wireview.conf` and restarting `wireview.service`.
- **Per-application attribution** uses `wireview/traffic.bpf.c` eBPF socket packet counters mapped to each socket's executable (including normalized Snap executable paths). Traffic delegated to a separate proxy or helper daemon is attributed to that socket's owning executable.
- **Retention**: Minute totals are kept for 90 days; second-level samples power the live 5-minute graph.
- **Firewall rules**: Blocks apply to attributable IP sockets (including active sockets once applied) and persist across reboots. Wireview attaches its own filters and leaves UFW rules untouched.

### Offline City-Level Geolocation (Optional)
Wireview ships with the December 2026 [DB-IP IP to Country Lite](https://db-ip.com/db/download/ip-to-country-lite) database and [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) map geometry. For city-level estimates, install a compatible `.mmdb` database (such as GeoLite2 City):

```sh
sudo install -D -m 0644 /path/to/GeoLite2-City.mmdb /etc/wireview/geoip.mmdb
sudo systemctl restart wireview.service
```

---

## Project Structure

```text
wireview/
├── Makefile                    # Builds eBPF object (build/traffic.bpf.o), runs tests, packages .deb
├── packaging/                  # Debian packaging scripts, .desktop entries, systemd unit
├── tests/                      # Unit & geometry tests (test_monitor.py, test_visual_geometry.py)
└── wireview/
    ├── traffic.bpf.c           # eBPF C program for socket attribution & blocking
    ├── service.py              # System daemon collecting metrics and applying rules
    ├── store.py                # Local persistence & 90-day retention
    ├── linux.py                # Interface, ARP/NDP neighbor, and hardware sensor readers
    ├── ui.py                   # GTK 4 / Cairo desktop dashboard
    ├── demo.py                 # Sample data provider for --demo mode
    └── dbip-country-lite.mmdb  # Bundled offline IP-to-country database
```

---

## Testing & Verification

Run the automated test suite (compiles the eBPF object and tests retention, alerts, rule persistence, physical link accounting, destination breakdowns, and Unix socket authorization):

```sh
make test
```

### Operational Checks & Recovery
- Check service health: `systemctl status wireview.service` or `sudo journalctl -u wireview.service -b`
- Temporary manual detach (for troubleshooting):
  ```sh
  sudo systemctl stop wireview.service
  cd /opt/wireview && sudo /usr/bin/python3 -m wireview.service --detach
  ```
- Uninstall: `sudo apt remove wireview` (stops the service and detaches filters while preserving the local database).
