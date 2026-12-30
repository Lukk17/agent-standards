# BIOS Settings

Read this to read motherboard firmware settings from Linux without a reboot, and to keep a backup of them. The BIOS here means the motherboard firmware setup, UEFI on any current board. The rules live in [SKILL.md](../../SKILL.md). Wake settings are used in [wake-sources.md](wake-sources.md), sleep modes in [sleep-and-hibernation.md](sleep-and-hibernation.md).

Reading is free. Writing any firmware variable from Linux is never done by the agent, because a wrong byte can stop the board from starting. A setting changes only in the firmware setup screen, by the owner.

---

### Discover the board and firmware

Read-only:

1. `cat /sys/class/dmi/id/board_vendor /sys/class/dmi/id/board_name /sys/class/dmi/id/bios_version /sys/class/dmi/id/bios_date`.
2. `ls /sys/class/firmware-attributes/` exists only where the vendor driver supports it.
3. `ls /sys/firmware/efi/efivars/` lists the stored variables. Many are readable by a normal user.

---

### Dell, HP and Lenovo: firmware-attributes

These vendors expose settings through the kernel's firmware attributes class. The kernel ABI document `Documentation/ABI/testing/sysfs-class-firmware-attributes` describes it as "A sysfs interface for systems management software to enable configuration capability on supported systems", with Dell, HP and Lenovo extensions. Each setting is a folder with `type`, `current_value` and, for a list, `possible_values`:

```bash
grep -H . /sys/class/firmware-attributes/*/attributes/*/current_value
```

The same interface can write a setting, which the agent never does.

---

### Other boards: decode the setup menu

Most desktop boards have no such driver. Their settings live in EFI variables, and the meaning of each byte is in the setup forms inside the firmware image. Measured on one host with an AMI firmware:

1. Download the image for exactly the version `bios_version` shows, from the board vendor's support page. A different version can move every offset.
2. Unpack it with UEFIExtract from UEFITool (https://github.com/LongSoft/UEFITool), and print the setup forms of the module that holds them with IFRExtractor-RS (https://github.com/LongSoft/IFRExtractor-RS). Each question names a variable store, an offset and a size, and lists its options.
3. Copy the variable named there, `/sys/firmware/efi/efivars/<Name>-<GUID>`, to a work folder. The first four bytes are the variable attributes, so the data starts at byte 5. For example `od -An -tx1 /sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c` printed `06 00 00 00 00` on a machine with Secure Boot off: attributes 6, value 0.
4. Read the byte at each offset and match it against the options. Check a few known settings first, such as one the owner remembers changing, before trusting the rest.
5. Some questions are marked hidden or come from vendor tool variables. Label those values inferred, with medium confidence.

Keep the image, the decoded forms and the copied variables in one folder outside any repository, and note the folder in `MACHINE.md`. Nothing in this procedure writes to a variable.

---

### Saving a settings profile

Gigabyte boards, and others in a similar way, can store the whole setup inside the firmware. A Gigabyte X470 board manual, Save & Exit tab, says: "Save Profiles: This function allows you to save the current BIOS settings to a profile. You can create up to 8 profiles", and the same profile can go to a USB stick through "Select File in HDD/FDD/USB". Its "Load Profiles" brings the settings back after a reset to defaults, which a firmware update or a hard power cut on a dual BIOS board can cause. The manual was read from a downloaded copy, its URL was not recorded.

Ask the owner to save a profile after every deliberate firmware change, and once more to a USB stick. UNVERIFIED: the file format of the USB export, and whether a profile loads into a newer firmware version.

The decoded EFI variables from the section above are a second backup the owner can read: a plain text list of every setting and its value, kept beside `MACHINE.md`. It cannot be loaded back, so it is a record, not a restore.
