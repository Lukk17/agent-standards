# Wake Sources

Contents:

- [Discover what may wake the machine](#discover-what-may-wake-the-machine)
- [How Linux arms a wake source](#how-linux-arms-a-wake-source)
- [An allow-list rule](#an-allow-list-rule)
- [Wake on LAN for one network card](#wake-on-lan-for-one-network-card)

Read this when the machine wakes by itself from sleep or hibernation, to allow or block one wake source, or to set up Wake on LAN, which wakes the machine with a network packet. The rules live in [SKILL.md](../../SKILL.md). Sleep modes are in [sleep-and-hibernation.md](sleep-and-hibernation.md), the firmware side in [bios-settings.md](bios-settings.md).

The rule below ran on one host with an AMD desktop board, s2idle and hibernation. Kernel behaviour was read from the Linux source. Commands that were not executed are marked UNVERIFIED.

---

### Discover what may wake the machine

Read-only:

1. `cat /proc/acpi/wakeup` lists the ACPI wake sources, each with `*enabled` or `*disabled` and the PCI device behind it.
2. `grep -H . /sys/bus/pci/devices/*/power/wakeup /sys/bus/usb/devices/*/power/wakeup 2>/dev/null | grep enabled` lists every device whose wake flag is on.
3. `lsusb -t` and `lspci -nn` name the devices behind those paths.
4. After an unwanted wake: `journalctl -b -k | grep -i -E 'wake|PM: '` and `cat /sys/power/pm_wakeup_irq` where it exists.

Ask the owner what was plugged in and switched on during the night. A wireless keyboard receiver or a mouse that moves on the desk is the usual cause.

---

### How Linux arms a wake source

1. Before sleep, `acpi_enable_wakeup_devices` in `drivers/acpi/wakeup.c` arms an ACPI wake source only when `device_may_wakeup` is set for its device or a driver prepared it. So `/proc/acpi/wakeup` can show nothing enabled while awake, and the source is still armed at sleep time.
2. A USB device can wake the machine only through its USB controller, and the PCI suspend path of the controller uses the controller's own wake flag (`drivers/usb/core/hcd-pci.c`). With wake off on the controller and the bridge above it, no USB device behind them can wake the machine.
3. `usbhid` turns wake on again for every boot keyboard interface when it starts (`device_set_wakeup_enable(&dev->dev, 1)` in `drivers/hid/usbhid/hid-core.c`). That happens after the `usb_device` add and bind events, so a udev rule that turns off wake on single USB devices loses to it. Block USB wake at the controller instead.
4. In hibernation a USB receiver sends a plain remote wakeup signal with no key data, so allowing only some keys to wake the machine is impossible. Seen on one host with a wireless keyboard dongle.
5. The power button is a fixed ACPI event and is not affected by any of these flags.

---

### An allow-list rule

Turn wake off on every PCI and USB device at add and bind, except the ones listed, in `/etc/udev/rules.d/71-wake-allow-list.rules`:

```text
ACTION!="add|bind", GOTO="wake_allow_list_end"

SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{power/wakeup}=="enabled", ATTR{power/wakeup}="disabled"
SUBSYSTEM=="pci", ATTR{vendor}=="0x<vendor>", ATTR{device}=="0x<device>", GOTO="wake_allow_list_end"
SUBSYSTEM=="pci", ATTR{power/wakeup}=="enabled", ATTR{power/wakeup}="disabled"

LABEL="wake_allow_list_end"
```

1. Every PCI device loses wake, so USB controllers and their bridges do too, which blocks every USB device, as above. Leave out the exception line when only the power button should wake the machine.
2. The owner backs up the old rule under a name that does not end in `.rules`, installs the new one, runs `sudo udevadm verify /etc/udev/rules.d/71-wake-allow-list.rules` and `sudo udevadm control --reload`, then writes `disabled` once into every enabled `power/wakeup`, or reboots.
3. Check: no `power/wakeup` file shows `enabled` except the listed device, and `/proc/acpi/wakeup` shows no enabled line while awake.
4. Test it the way it failed: a night of sleep or hibernation with the receiver plugged in.

Undo: copy the backup back and reboot.

---

### Wake on LAN for one network card

Wake on LAN needs three things: the firmware option on, with ErP off (ErP cuts power to the card in soft off), the card's wake flag on in Linux, and the magic packet mode on in the network settings.

1. The exception line above keeps the wake flag of one card, matched by vendor and device id from `lspci -nn`, for example `8086:1539` for an Intel I211.
2. Why the exception is needed: the `igb` driver sets the wake flag when it probes the card (`device_set_wakeup_enable` in `igb_main.c`), and a rule that turns it off at bind wins. Setting the same Wake on LAN mode again through `ethtool` or NetworkManager does not turn it back on, because the ethtool netlink handler returns early when nothing changed (`if (!mod) return 0;` in `net/ethtool/wol.c`), so the driver never runs `device_set_wakeup_enable` again.
3. The owner then writes `enabled` once to `/sys/bus/pci/devices/<address>/power/wakeup`, and sets the profile: `nmcli connection modify "<profile>" 802-3-ethernet.wake-on-lan magic`.
4. Check: the card's `power/wakeup` shows `enabled`, every other device `disabled`, and `nmcli -g 802-3-ethernet.wake-on-lan connection show "<profile>"` prints `magic`. The card arms its ACPI wake source only at sleep time, so `/proc/acpi/wakeup` still shows nothing enabled while awake.
5. Test from another machine on the same network with `wakeonlan <mac>` or `etherwake`, from sleep and from hibernation. Wake from power off depends on the firmware. UNVERIFIED on the host, which had no cable in at the time.

Undo: restore the rule without the exception, write `disabled` to the card's `power/wakeup`, and set the profile back with `802-3-ethernet.wake-on-lan default`.
