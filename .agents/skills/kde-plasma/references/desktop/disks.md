# Disks

Contents:

- [Disk names in Dolphin](#disk-names-in-dolphin)
- [Rename a Windows partition](#rename-a-windows-partition)
- [Low disk space warning](#low-disk-space-warning)

Read this to change the name a disk or partition shows under in Dolphin and in Disks and Devices, and to set when Plasma warns about low disk space. The rules live in [SKILL.md](../../SKILL.md). Every partition table and filesystem change is a root action the owner runs, after a snapshot or a backup.

Measured on one host with Plasma 6 and KDE Frameworks 6. Commands that were not executed are marked UNVERIFIED.

---

### Disk names in Dolphin

Dolphin and the Disks and Devices applet take names from Solid, the KDE hardware layer, which reads udisks. Read in the Solid source, `src/solid/devices/backends/udisks2/udisksdevice.cpp`:

1. `Device::description()` first asks `property("HintName")`. That is a Qt object property, not the udisks `HintName` that a udev `UDISKS_NAME` rule sets, so such a rule has no effect in KDE. Measured on one host: a `UDISKS_NAME` rule changed the name in udisks and nothing in Dolphin.
2. For a volume, `volumeDescription()` uses the filesystem label `IdLabel`, and only when that is empty the partition `Name`, which is the GPT partition name.

So the ways to rename are, in order:

1. Set the filesystem label. For btrfs the owner runs `sudo btrfs filesystem label <mount point> <label>`, then `sudo udevadm trigger --action=change /dev/<device>`. Check first that nothing mounts the filesystem by label: `grep -n LABEL= /etc/fstab /etc/crypttab` and the kernel command line.
2. For a partition whose filesystem has no label, set the GPT partition name, below.
3. A whole disk with no partition table, such as a card reader slot, has neither, so KDE cannot rename it today.

Check with `lsblk -o NAME,LABEL,PARTLABEL` and `udisksctl info -b /dev/<device> | grep -E 'IdLabel|Name:'`, then look in Dolphin.

---

### Rename a Windows partition

Changing the label of a Windows NTFS filesystem needs it unmounted and changes what Windows shows too. When only Linux should show a new name and the filesystem has no label, change the GPT partition name instead. It is a field in the partition table entry and nothing in Windows boots by it:

1. Windows boot finds its partition by disk GUID and partition GUID. Microsoft's `BcdDeviceQualifiedPartitionData` class (https://learn.microsoft.com/en-us/previous-versions/windows/desktop/bcd/bcddevicequalifiedpartitiondata) "uniquely identifies a boot partition by its partition style, disk signature, and partition identifier", and on GPT the identifier "is the partition signature as a GUID".
2. Drive letters are stored in the registry key `MountedDevices`, and for a GPT partition its value holds `DMIO:ID:` followed by the partition GUID. That is community evidence, the winreg-kb reference (https://winreg-kb.readthedocs.io/en/latest/sources/system-keys/Mounted-devices.html) and the libguestfs drive mapping code, not a Microsoft page. Medium to high confidence.
3. BitLocker measures the partition table only in PCR 5, and its default profiles leave PCR 5 out. Microsoft's BitLocker configuration page (https://learn.microsoft.com/en-us/windows/security/operating-system-security/data-protection/bitlocker/configure) lists "PCR 5 GPT/Partition Table" and says "The default platform validation profile secures the encryption key against changes to the following PCRs: PCR 0, PCR 2, PCR 4, PCR 11", and with Secure Boot it uses PCR 7 and PCR 11. Its countermeasures page adds "we don't recommend storing a hash of a disk partition table in PCR 5". A BitLocker volume whose owner set a custom profile with PCR 5 would ask for the recovery key, so check `manage-bde -protectors -get C:` in Windows first if BitLocker is on.
4. The filesystem UUID and the partition GUID do not change, so an `/etc/fstab` line that mounts the partition by its NTFS UUID keeps working. Measured on a GPT image file with util-linux 2.42: `sfdisk --part-uuid` printed the same GUID before and after `--part-label`, and `sfdisk --verify` found no errors.

Steps, each a root action by the owner, with `<disk>` and `<n>` read from `lsblk -o NAME,PARTLABEL,PARTUUID,FSTYPE,MOUNTPOINTS`:

1. Check the table: `sudo sfdisk --verify /dev/<disk>`. Stop on any error.
2. Back up the table sectors: `sudo sfdisk -O /root/sfdisk-backup --backup-pt-sectors /dev/<disk>`. It writes one file per area, named `<prefix>-<disk>-<offset>.bak`, for the protective MBR, the GPT header and entries, and their backup copies at the end of the disk. The `sfdisk` manual shows how `dd` writes such a file back.
3. Unmount the partition if Linux mounts it: `sudo umount /dev/<disk>p<n>`.
4. Rename: `sudo sfdisk --lock --part-label /dev/<disk> <n> "<new name>"`. The manual: `--part-label` "Change the GPT partition name (label)".
5. Let udev and udisks see it: `sudo udevadm trigger --action=change /dev/<disk>p<n>`, then mount it again with `sudo mount /dev/<disk>p<n>` or `sudo mount -a`.
6. Check: `lsblk -o NAME,PARTLABEL`, `findmnt` for the mount, and the name in Dolphin. Boot Windows once and check its drive letter.

Undo: run step 4 again with the old name, which `lsblk -o PARTLABEL` showed before the change. The rename and the backup ran on an image file only. UNVERIFIED on a real Windows disk until the owner boots Windows after it.

---

### Low disk space warning

The kded module `freespacenotifier` warns from `~/.config/freespacenotifierrc`, group `General`. Read in its Plasma 6 source (`freespacenotifier.kcfg` and `freespacenotifier.cpp` in plasma-workspace):

1. It warns when free space drops below the smaller of `minimumSpace`, in MiB with a maximum of 100000, and `minimumSpacePercentage` of the partition size. So a percentage alone does nothing while `minimumSpace` keeps its default of a few hundred MiB. Set both.
2. It watches every writable mounted partition, not only `/` and `/home`, and repeats the warning about every hour while a partition stays below the limit. A data partition that is meant to be nearly full warns too.
3. Because of the 100000 MiB cap, a partition over about 1 TB warns below about 98 GiB free instead of the percentage.

Change it live, after a backup of the file if it exists:

```bash
kwriteconfig6 --file freespacenotifierrc --group General --key minimumSpacePercentage 10
```

```bash
kwriteconfig6 --file freespacenotifierrc --group General --key minimumSpace 100000
```

Then reload the module with `qdbus6 org.kde.kded6 /kded org.kde.kded6.unloadModule freespacenotifier` and `qdbus6 org.kde.kded6 /kded org.kde.kded6.loadModule freespacenotifier`. Check with `kreadconfig6 --file freespacenotifierrc --group General --key minimumSpacePercentage` and that `qdbus6 org.kde.kded6 /kded org.kde.kded6.loadedModules` lists it.

Undo: the same `kwriteconfig6` lines with `--delete` in place of the value, then reload the module.
