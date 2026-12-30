# btrfs Subvolumes and LUKS

Read this before adding a btrfs subvolume, to keep fast-changing data such as Docker out of root snapshots, and to turn on TRIM through LUKS2 encryption. TRIM tells the solid state drive which blocks are free. The rules live in [SKILL.md](../../SKILL.md). Taking and limiting snapshots is in [snapper-rollback.md](snapper-rollback.md).

The steps ran on one host with snapper, a LUKS2 root and the Docker containerd image store. Commands that were not executed are marked UNVERIFIED.

---

### Why a separate subvolume

A snapper root snapshot covers one subvolume, usually `@`, and every folder inside it. A top-level subvolume, created beside `@` rather than inside it, is in no root snapshot. Data that changes a lot and is easy to rebuild belongs there: container images, build caches, virtual machine disks.

Docker with the containerd image store keeps images in `/var/lib/containerd`, not in `/var/lib/docker`, and `docker info` then shows `driver-type: io.containerd.snapshotter.v1`. Measured on one host: one old root snapshot held tens of gigabytes of deleted images in `/var/lib/containerd`, and pruning Docker freed nothing until that snapshot went.

---

### Move Docker to its own subvolumes

Every step is a root action. The owner runs them, after reading the whole list, with the values filled in from `findmnt` and `/etc/fstab`.

1. Take a snapper snapshot "before docker subvolumes" and copy `/etc/fstab` to `/etc/fstab.bak-<date>`.
2. Stop the users of the data: `sudo systemctl stop docker.socket docker.service containerd.service`.
3. Mount the btrfs top level: `sudo mount -o subvolid=5 /dev/mapper/<luks-name> /mnt/btrfs-top`. The device is the `SOURCE` of `findmnt -no SOURCE /` without the `[/@]` part.
4. Create the subvolumes: `sudo btrfs subvolume create /mnt/btrfs-top/@docker` and the same for `@containerd`.
5. Copy with reflinks, which shares the blocks and costs no extra space: `sudo cp -a --reflink=always /var/lib/docker/. /mnt/btrfs-top/@docker/` and the same for containerd. Set the modes of the old folders on the new roots, `710` for `@docker` and `700` for `@containerd` on a default install, read with `stat -c %a`.
6. Compare entry count and bytes of the old and new trees, for example with `sudo find <dir> | wc -l` and `sudo du -sb <dir>`. Stop if they differ.
7. Rename the old folders to `/var/lib/docker.old` and `/var/lib/containerd.old`, and create empty mount points with the same modes.
8. Add one `/etc/fstab` line per subvolume, with the UUID and options the root line already uses:

```text
UUID=<fs-uuid> /var/lib/docker btrfs subvol=/@docker,defaults,noatime,compress=zstd:1,nofail,x-systemd.before=containerd.service,x-systemd.before=docker.service 0 0
```

9. `sudo systemctl daemon-reload`, `sudo mount /var/lib/docker /var/lib/containerd`, then `sudo findmnt --verify`, then start containerd, `docker.socket` and `docker.service`, and unmount `/mnt/btrfs-top`.
10. Check: `findmnt /var/lib/docker` shows the new subvolume, `systemctl show -p Before var-lib-docker.mount` lists both services, `docker system df` shows the same counts as before, and the Docker and containerd journals show no new warning.
11. After the next normal reboot works, the owner deletes the `.old` folders and the snapshots that still hold the old data. Only then does the space come back.

`x-systemd.before=` comes from the `systemd.mount` manual: it "configures a Before= or After= dependency on another systemd unit" and is "particularly useful for mount point declarations with nofail option". With `nofail` and no ordering, Docker can start on the empty mount point before the subvolume is mounted.

Undo: stop the three units, unmount both folders, copy the fstab backup back, remove the two empty mount points, rename the `.old` folders back, `daemon-reload`, start Docker. Or boot the snapshot from step 1.

---

### TRIM through LUKS2

Without it the solid state drive never learns which blocks are free behind the encryption. Check first, read-only: `cat /sys/block/dm-<n>/queue/discard_max_bytes` is `0` when discards do not pass. The owner reads the header flags with `sudo cryptsetup luksDump /dev/<partition>`.

The Arch Wiki page "dm-crypt/Specialties", section "Discard/TRIM support for solid state drives (SSD)", LUKS2: "TRIM support can be enabled by using the --allow-discards --persistent options when opening it. The allow-discards flag will be written into the LUKS2 header and the option will be automatically used whenever the LUKS2 device is opened." On an open device the same works through `refresh`, which the `cryptsetup-refresh` manual describes as "Adding option --persistent stores any combination of device parameters above in LUKS2 metadata":

```bash
sudo cryptsetup --allow-discards --persistent refresh <luks-name>
```

Then `discard_max_bytes` is not `0`, and `sudo fstrim -v /` trims once. `fstrim.timer` runs it weekly when enabled.

The cost, from the same wiki section: "Minimal data leakage in the form of freed block information, perhaps sufficient to determine the filesystem in use, may occur on devices with TRIM enabled." Someone reading the raw disk sees which blocks are empty, not their contents. Tell the owner before the change.

Undo: `sudo cryptsetup --persistent refresh <luks-name>` without `--allow-discards` writes the flags again with none set. UNVERIFIED, not run on the host.

---

### Do not

1. Never `btrfs subvolume delete` `@`, `@home` or `.snapshots`.
2. Never move a live database or Docker folder while its service runs.
3. Never put a fast-changing subvolume inside `@`, because the next root snapshot keeps all of it.
