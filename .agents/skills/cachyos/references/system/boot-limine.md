# Boot: Limine, Snapshot Entries, Recovery

Contents:

- [Discover how this machine boots](#discover-how-this-machine-boots)
- [Changing boot options](#changing-boot-options)
- [Default entry](#default-entry)
- [A memtest entry](#a-memtest-entry)
- [Snapshot boot entries and restoring](#snapshot-boot-entries-and-restoring)
- [Recovery from a live ISO](#recovery-from-a-live-iso)
- [Do not](#do-not)

Read this before changing the kernel command line, the bootloader or the initramfs, before restoring a snapshot, or when the machine does not boot. The rules live in [SKILL.md](../../SKILL.md).

---

### Discover how this machine boots

Read-only unless marked. Compare every answer with the Boot and Storage sections of `MACHINE.md`, and never touch a disk it lists as never-touch.

1. Which bootloader: `bootctl status` reports the current boot loader, and `efibootmgr` lists the firmware entries and `BootOrder`. Another operating system, such as Windows, usually has its own firmware entry. `limine-scan` exists to add other systems to the Limine menu.
2. The boot partition: `findmnt /boot` and `lsblk -f`. A vfat `/boot` is often mounted `umask=0077`, so listing it needs root: the owner runs `sudo ls /boot`.
3. The root device: `findmnt /`, and `lsblk -o NAME,FSTYPE,MOUNTPOINTS` for a LUKS mapping. With systemd hooks the initramfs unlocks LUKS through `sd-encrypt`.
4. The kernel command line in use: `cat /proc/cmdline`. Its source of truth on CachyOS with Limine is `/etc/default/limine`, key `KERNEL_CMDLINE[default]`, alongside `ESP_PATH` and `BOOT_ORDER`. The entries of the generated `/boot/limine.conf` are rewritten by `limine-mkinitcpio`, so edits to them do not stick. The header lines above the first entry are the exception, see [Default entry](#default-entry).
5. Packages and hooks: `pacman -Q limine limine-mkinitcpio-hook limine-snapper-sync` and `ls /usr/share/libalpm/hooks/ | grep -i -E 'limine|snap'`. `limine-mkinitcpio-hook` builds the initramfs and kernel entries on kernel upgrades. `limine-snapper-sync` turns snapper snapshots into boot entries.
6. Snapshot entry settings: `/etc/limine-snapper-sync.conf`, for example `LIMIT_USAGE_PERCENT`, `EXCLUDE_SNAPSHOT_ENTRIES` and `RESTORE_METHOD`. Its documentation is local at `/usr/share/doc/limine-snapper-sync/README.md`. Read it before acting.

---

### Changing boot options

1. Snapshot, and keep a copy: the owner runs `sudo cp -a /etc/default/limine /etc/default/limine.bak.$(date +%s)`.
2. The owner edits `/etc/default/limine`. Copy the LUKS and `root=` parameters exactly from the current `/proc/cmdline`, because a typo in them means no unlock.
3. Regenerate: `sudo limine-mkinitcpio`, and read its output for errors.
4. Reboot. If the default entry fails, choose the fallback kernel, the fallback initramfs, or a snapshot entry, then restore the backup.
5. The same regeneration applies after changing `/etc/mkinitcpio.conf` or files in `/etc/mkinitcpio.conf.d/`. Snippets a hardware tool generated are not edited by hand, see [nvidia-driver.md](../hardware/nvidia-driver.md).

UNVERIFIED end to end. The tool names were verified on one host.

Check a Limine deploy after a `limine` package upgrade. The package hook copies the new loader to the boot partition, and the running loader changes only after the next reboot, so a version mismatch before that reboot is expected:

1. The hook ran: `grep -A3 'upgraded limine' /var/log/pacman.log | tail -4` shows "Limine EFI install completed successfully".
2. The packaged version: `strings /usr/share/limine/BOOTX64.EFI | grep 'Limine 1'`.
3. The running version after the reboot: `bootctl status` shows `Product: Limine <version>`, and so does `tail -c +5 /sys/firmware/efi/efivars/LoaderInfo-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f | tr -d '\0'`.

Measured on one host over several upgrades: the three agreed after each reboot. Whether the deployed file on the boot partition matches the package byte for byte needs root and is UNVERIFIED there.

---

### Default entry

Limine's `CONFIG.md`, shipped as `/usr/share/doc/limine/CONFIG.md`, defines the two header options:

1. `remember_last_entry`: "If set to `yes`, remember last booted entry. Takes precedence over `default_entry`". With it on, an entry chosen once by hand, such as a memory test or another operating system, starts again on the next boot after the timeout.
2. `default_entry`: "Can be a 1-based entry index (e.g. `1`), or an entry path (e.g. `OSes/Arch Linux`)". An index counts the visible menu lines, so an entry added above it moves the default. A path does not move. "A value that does not name a bootable entry still counts as set, but disables autoboot", so a wrong path stops at the menu with no timeout rather than booting the wrong entry.

So a permanent default is a path plus `remember_last_entry: no`. The exact path of the entry that booted last is in the EFI variable `LimineLastBootedEntry`. Read it without the four attribute bytes: `for f in /sys/firmware/efi/efivars/LimineLastBootedEntry-*; do tail -c +5 "$f" | tr -d '\0'; echo; done`. Measured on one host: it printed `CachyOS/linux-cachyos`, from two variables with different GUIDs that held the same path.

`limine-entry-tool` keeps every header line above the first `/` entry unchanged when it rewrites the file, writes `default_entry` and `remember_last_entry` only into the first template, and has no `/etc/default/limine` variable for them, read in its source by a helper and not re-read here. So the change is a hand edit of the header, by the owner:

1. Copy the file first, because a FAT boot partition is in no snapshot: `sudo cp -a /boot/limine.conf /boot/limine.conf.bak-<date>`.
2. Edit only the header lines, `default_entry: <directory>/<kernel entry>` and `remember_last_entry: no`, under the lock the tool uses, `sudo flock /run/lock/boot-partition.lock <editor> /boot/limine.conf`. The `+` in front of a directory name in the file is not part of the path.
3. If `ENABLE_ENROLL_LIMINE_CONFIG=yes` is set in `/etc/default/limine`, run `sudo limine-enroll-config` afterwards. `/etc/limine-entry-tool.conf` warns: "Enabling this will PREVENT booting if you modify limine.conf without re-enrolling it afterward."
4. Reboot twice, once choosing another entry by hand, and check that the default comes back.

UNVERIFIED: the boot behaviour of this change, not yet tested on a host.

---

### A memtest entry

Arch's `memtest86+-efi` package installs `/boot/memtest86+/memtest86x64.efi` (file list from the Arch package search, `https://archlinux.org/packages/extra/any/memtest86+-efi/files/json/`). With `/boot` as the boot partition, the file is already where Limine can start it. Add the entry with `limine-entry-tool`, whose README shows:

```bash
sudo limine-entry-tool --add-efi "Memtest86+" "/boot/memtest86+/memtest86x64.efi" --priority 10
```

The README says `--priority` sets the "position in the boot order in limine.conf (default: 50, middle of range)", and "If an entry with the same name exists, it will not be overwritten without `--overwrite`". It goes in at the top level of the menu, so a numeric `default_entry` can move, see [Default entry](#default-entry). Remove it with `sudo limine-entry-tool --remove-efi-path "/boot/memtest86+/memtest86x64.efi"`.

With `remember_last_entry: yes`, the next boot after a memory test starts the memory test again. UNVERIFIED: the entry itself was not added on a host.

---

### Snapshot boot entries and restoring

Per the local `limine-snapper-sync` README: each snapper snapshot gets a boot entry together with its matching kernel files, stored on the boot partition. Deleting a snapshot removes the entry and its kernel files, and snapshots created before the tool was installed get no entries. This is how a rollback keeps the kernel in step with the restored root, which a plain btrfs restore does not.

Restoring when a change broke the system but it still boots:

1. Reboot, open the Limine menu, and choose a snapshot from the Snapshots submenu. It boots read-only. Pick one from before the bad change. Pre snapshots of pacman transactions carry the command in their description.
2. Check that the snapshot works. A notification offers to restore. The command line equivalent is `limine-snapper-restore`, run by the owner inside the booted snapshot before rebooting into the normal system. An agent never drives it.
3. The restore method comes from `RESTORE_METHOD` in the configuration. Read what it means in the README before restoring.
4. Reboot into the normal entry and verify as the `arch-linux` skill describes after a rollback: kernel against package, failed units, package integrity, and a change log entry in `MACHINE.md`.
5. `limine-snapper-restore --kernels <snapshot id>`, run as root, restores only the kernel files from one snapshot, for the case where the kernel and root disagree. UNVERIFIED.
6. `limine-snapper-list` and `limine-snapper-info` show entries and their status.
7. A snapshot boot is read-only, so some services fail to start there. That is expected, and a reason to restore promptly if that is the choice.

`/home` is usually a separate subvolume outside every snapshot, so a restore does not touch it.

---

### Recovery from a live ISO

When no entry boots. Needs a CachyOS live USB from `https://cachyos.org/download/` and the owner at the keyboard.

1. Boot the live ISO and run `cachy-chroot` (package `cachy-chroot` in the `[cachyos]` repository), which mounts the installed system, including the LUKS unlock and the btrfs subvolumes, and enters a chroot. Do not `pacman -Sy` it on the live system. If it is missing there, follow `https://wiki.cachyos.org/features/cachy_chroot/`.
2. Select the root partition, accept the CachyOS btrfs subvolume preset, and mount the boot partition at `/boot` when asked. Without `/boot`, kernels and the bootloader cannot be repaired.
3. Inside the chroot: `pacman -Syu` if a half finished upgrade is the cause, then `mkinitcpio -P`, then `limine-mkinitcpio`. If the Limine EFI file itself is missing, `limine-install` from `limine-mkinitcpio-hook` reinstalls it. Read its help before running it, and check with `efibootmgr` afterwards that the other operating systems' entries survived.
4. Exit the chroot, reboot, remove the USB.
5. Prefer rolling back to a snapshot over repairing in a chroot when an upgrade caused it.

UNVERIFIED. The package and tool names were verified on one host, and the steps follow the CachyOS documentation.

---

### Do not

1. Edit the entries of `/boot/limine.conf` by hand for a permanent change. Only the header lines, as [Default entry](#default-entry) describes, survive a rewrite.
2. Run GRUB or systemd-boot commands on a Limine machine. `bootctl status` tells you which loader is current.
3. Use Btrfs Assistant or a raw btrfs command to restore the root subvolume. It does not know about the kernel files on `/boot`.
4. Delete `.snapshots`, or `btrfs subvolume delete` the live root.
5. Format or resize the boot partition, or touch another operating system's EFI partition.
6. Touch any disk `MACHINE.md` lists as never-touch, such as BitLocker volumes, while repairing anything.
