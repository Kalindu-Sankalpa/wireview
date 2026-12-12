# Wireview

Wireview is a local network monitor and manual application firewall for Ubuntu. It includes a traffic timeline, usage breakdowns, a destination map, application controls, an activity log, local neighbors, and hardware readings. The system service collects usage at startup and continues when the window closes. History, alert settings, and blocking rules stay on the computer.

## Try the desktop app

In a GNOME terminal, from this project folder:

```sh
/usr/bin/python3 -m wireview.ui --demo
```

The demo uses sample traffic and simulated blocking. It needs GTK 4 and Python's GTK and Cairo bindings, which are included in the Debian package dependencies.

## Install on the target Ubuntu computer

The package targets Ubuntu 26.04 amd64 and is built for the desktop account that builds it. Rebuild as your desktop user after changing the source:

```sh
make package
sudo apt install ./build/wireview_0.6.2_amd64.deb
wireview
```

The installation starts and enables the system service. The desktop notifier starts at the next graphical login. Run `wireview-notifications` from a terminal to start the notifier for the current session. Alert events appear in **Activity**.

The build uses `make`, `gcc`, `clang` with a BPF target, Linux userspace headers, and `dpkg-deb`. The Ubuntu host used for development already had these tools. Build the package as the desktop user even when installing it with administrator access.

Open **Settings** from the gear in the title bar. Use it to choose your theme, animations, traffic range, and map origin. Set your monthly allowance and reset day there. A limit of zero disables the allowance. In a month shorter than the selected day, it resets on the last day. Desktop notifications can be turned off together or by category. Activity keeps the event record while notifications are muted. Wireview resumes desktop notifications with new events.

Firewall lists observed applications. A saved block persists across reboots and is shown as active only when the service confirms it.

## Explore traffic

The sun or moon control switches Wireview between monochrome light and dark themes. The theme is remembered between launches. Tab indicators slide and views crossfade when desktop animations are enabled.

- **Graph** shows upload and download as rounded curves between recorded measurements. The five-minute live plot uses a short display buffer to keep the right edge aligned with incoming samples. Normal sampling jitter is joined, and interruptions remain gaps. Range changes and navigation crossfade when desktop animations are enabled. Hover to read a recorded sample. The footer shows current measured speed, totals, and LAN and WAN estimates. Click the history preview or drag the slider to pin a point in time. Return to live traffic with **Now**.
- **Breakdown** ranks applications and destination IPs, groups traffic by protocol and port, and separates local addresses from public Internet destinations. Where geolocation data is available, it also groups traffic by country. View an application from its list to narrow traffic and destinations to that executable.
- **Map** shows approximate public destinations as single arcs from the origin. The origin starts at the representative location of your system time zone. Choose **Set origin** and click the map to change it. Scroll over the map to zoom at your pointer, click and drag to pan, or use **Fullscreen** for a larger view. **Esc** returns to the windowed layout. The arcs connect approximate locations and do not trace network hops. **Recent only** restricts the display to destinations observed in the last 30 seconds.
- **Apps and Firewall** support search and sorting by transferred bytes, download, upload, or name. Apps can show just entries with traffic in the selected range. Firewall can show just saved blocks.
- **Activity** records new applications, usage notifications, and successful firewall changes. Filter by event type or search the retained log. **Devices** reads the host's ARP and NDP neighbor cache. It reflects devices observed by this computer, so quiet or unreachable devices may be absent. **Hardware** reads CPU utilization, memory, root disk usage, and available Linux temperature sensors.

### Offline IP locations

Wireview includes the December 2026 [DB-IP IP to Country Lite database](https://db-ip.com/db/download/ip-to-country-lite). It places public destinations at representative country positions. IP addresses stay on this computer. To use city estimates, supply a compatible City database such as GeoLite2 City:

```sh
sudo install -D -m 0644 /path/to/GeoLite2-City.mmdb /etc/wireview/geoip.mmdb
sudo systemctl restart wireview.service
```

The map background uses [Natural Earth land data](https://www.naturalearthdata.com/about/terms-of-use/). The demo includes labeled example locations and needs no GeoIP database.

## How traffic is counted

The computer-wide allowance counts upload and download interface bytes on hardware-backed links. That includes Internet and LAN traffic crossing those links, with one observation at the link instead of counting VPN tunnel and link totals together. Loopback, container-only bridges, and other virtual-only paths fall outside the default computer total. To monitor a different setup, set `WIREVIEW_INTERFACE_ARGS=--interface <name>` in `/etc/wireview.conf` then restart `wireview.service`. Repeat the option for additional non-overlapping interfaces. Monitor either a tunnel or its underlying interface for a given traffic path.

The application view uses eBPF socket packet counters. Headers, retransmissions, and offload can make those differ from file sizes and link counters. It attributes traffic to the socket's executable and groups its instances. Traffic owned by a separate helper, proxy, or shared socket may be reported separately or as unattributed. Versioned Snap executable paths are normalized to their current application path. System traffic contributes to the link total.

Destination history uses minute buckets with recent samples retained separately for the five minute view and recent map. Upgrading keeps past minute totals and begins a fresh set of recent destination samples. Destinations are the IP endpoints visible to the host, which can include VPN or proxy endpoints. Local/public classification is based on address ranges. Port-based categories are estimates, and some IPv6 extension headers and fragments cannot be assigned a port category. The bounded kernel map can lose short-lived destination entries during heavy connection churn. Destination totals and physical-link allowance totals use different measurements.

Traffic history retains minute totals for 90 days and second samples for recent graphs. A collection gap or missing link can leave a partial total. Uploads and downloads that occur before startup or while the service is unavailable cannot be reconstructed.

Blocking applies to packets on attributable IP sockets, including active sockets once the policy takes effect. Already queued data may still reach an application. A block does not cover traffic delegated to a different executable through a local proxy or Unix socket. Wireview attaches its own filters and leaves UFW's rules in place.

## Validate on the Ubuntu host

The build and the desktop, database, and local protocol tests can run without administrator access. Successfully compiling the eBPF object does not establish that the running kernel will accept or enforce it. Before relying on it:

1. Run `systemctl status wireview.service` and check the Overview status. If application tracking or filtering is unavailable, read `sudo journalctl -u wireview.service -b`. Link totals can still be available if the collector fails.
2. Transfer files to a second machine on your network and download from the Internet. Check uploads and downloads in Overview, and confirm the sending app appears in Applications. Repeat with IPv4, IPv6, UDP or QUIC, a VPN if used, and a transfer that began before the service started.
3. During a disposable test transfer, block the sending app from Firewall. Check that the current transfer and new connections stop. Restart the app and then Ubuntu, and confirm the rule remains. Unblock it and verify that new connections succeed.
4. Verify that collection continues with the window closed and that a new application and a small configured allowance both generate alerts.
5. Uninstall with `sudo apt remove wireview` if needed. Removal stops the service and detaches its filters. The local database is retained. For a temporary administrative recovery, stop the service, then run `cd /opt/wireview && sudo /usr/bin/python3 -m wireview.service --detach`. A later service start restores saved rules.

Run `make test` to compile the collector and exercise retention, alert thresholds, rule persistence and failure handling, physical link accounting, destination breakdowns, and Unix socket authorization. The socket test needs an environment that permits local Unix sockets.
