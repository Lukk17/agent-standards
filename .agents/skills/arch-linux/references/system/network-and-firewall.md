# Network and Firewall

Read this when Docker bridges show up in the network applet, when a container start breaks browser page loads, or when UFW blocks a container that talks to the host. The rules live in [SKILL.md](../../SKILL.md). Every change here is a root action the owner runs, and goes into the `MACHINE.md` change log with its undo.

The fixes ran on one host with NetworkManager, systemd-networkd off, Docker and UFW. Commands that were not executed are marked UNVERIFIED.

---

### Discover

Read-only:

1. Devices and who manages them: `nmcli device` and `ip -br link`. Docker creates `docker0`, one `br-<12 hex>` bridge per user network, and one `veth*` link per running container.
2. Connection profiles: `nmcli connection show`. A profile per Docker bridge means NetworkManager is managing them.
3. Docker networks and their subnets: `docker network ls`, then `docker network inspect <name> --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'`.
4. The firewall: the owner runs `sudo ufw status verbose`. Blocked packets show as `[UFW BLOCK]` in `journalctl -k`.

---

### Keep NetworkManager away from Docker links

Docker creates and deletes its bridges and veth links itself. When NetworkManager also manages them, they appear as connections in the desktop network applet and NetworkManager keeps profiles for them. Mark them unmanaged in a drop-in, `/etc/NetworkManager/conf.d/90-docker-unmanaged.conf`:

```ini
[keyfile]
unmanaged-devices=interface-name:docker0;interface-name:br-????????????;interface-name:veth*
```

Then the owner runs `sudo nmcli general reload conf`. The `NetworkManager.conf` manual, KEYFILE SECTION, `unmanaged-devices`: "Set devices that should be ignored by NetworkManager." Its Device List Format says `interface-name:` is a "Case sensitive match of interface name of the device. Simple globbing is supported with * and ?", so `br-????????????` matches exactly the twelve characters Docker uses and no other bridge.

The same manual adds that such a device "cannot be overruled by using the API" and that the `device*.managed` option "may be a better choice" where a device must be switchable later. Docker links never need to be, so the keyfile form fits.

Check: `nmcli device` shows them as `unmanaged`, `nmcli connection show` lists no Docker profile, and a throwaway container still reaches the internet, for example `docker run --rm <small-image> wget -qO- <url>`.

Undo: remove the file and run `sudo nmcli general reload conf`.

---

### Browser loads fail when a container starts

Symptom: Chrome cancels page loads with `ERR_NETWORK_CHANGED` each time a container starts or stops. Cause, measured on one host: the host end of each new veth link gets an IPv6 link-local address, and the browser treats that as a network change. A container in a restart loop makes it happen again and again.

Fix, `/etc/sysctl.d/70-docker-veth.conf`:

```ini
net.ipv6.conf.veth*.disable_ipv6 = 1
```

The `sysctl.d` manual: "A glob glob(7) pattern may be used to write the same value to all matching keys." A link created later gets the value too, because `99-systemd.rules` runs `systemd-sysctl --prefix=/net/ipv6/conf/$name` on every new network link. Containers keep IPv4 and IPv6. Only the host side of the bridge port loses IPv6.

Check after the next container start: `cat /proc/sys/net/ipv6/conf/veth<id>/disable_ipv6` prints `1`, and `ip -6 addr show dev veth<id>` prints nothing.

---

### UFW and containers that reach the host

UFW with "deny incoming" also drops traffic from a container to a service on the host, for example through `host-gateway`. A rule for the Docker address range lets it in:

```bash
sudo ufw allow from 172.16.0.0/12
```

That range covers `172.16.0.0` to `172.31.255.255` only. Docker hands out its default pools from that range first and then moves on to `192.168.x` networks, which the rule does not cover, so a container on such a network is dropped again with a `[UFW BLOCK]` line. UNVERIFIED: the order of the default pools comes from Docker's defaults, not from a measured run on a host that used them up.

When it happens: read the subnet with `docker network inspect`, then either the owner allows that subnet too, or sets `default-address-pools` inside `172.16.0.0/12` in `/etc/docker/daemon.json` so every new network stays inside the rule.

Keep the rule as narrow as the need. Do not open a port to the LAN for a container that only talks to the host.
