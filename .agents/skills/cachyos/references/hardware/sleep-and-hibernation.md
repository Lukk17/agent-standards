# Sleep and Hibernation

Contents:

- [Discover](#discover)
- [s2idle or S3](#s2idle-or-s3)
- [Hibernation with a swap file beside zram](#hibernation-with-a-swap-file-beside-zram)
- [Things that block hibernation](#things-that-block-hibernation)
- [Suspend-then-hibernate](#suspend-then-hibernate)

Read this to set up hibernation on a btrfs swap file next to the CachyOS zram swap, when a resume fails, or to choose between the two sleep modes. s2idle is sleep done by the kernel, S3 (the "deep" mode) is sleep done by the motherboard firmware. The rules live in [SKILL.md](../../SKILL.md). NVIDIA problems at resume are in [nvidia-suspend-resume.md](nvidia-suspend-resume.md), what may wake the machine in [wake-sources.md](wake-sources.md).

The setup ran for weeks on one host with a LUKS2 btrfs root, CachyOS zram and Limine. Commands that were not executed are marked UNVERIFIED.

---

### Discover

Read-only:

1. `cat /sys/power/mem_sleep` shows the sleep modes, the one in brackets is in use. `cat /sys/power/disk` shows the hibernation modes, `[disabled]` means the kernel refuses to hibernate now.
2. `busctl call org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager CanHibernate` answers `yes`, `no` or `na`.
3. `cat /proc/swaps` and `zramctl` show the swap devices and their priorities.
4. `cat /proc/cmdline` shows `resume=`, `resume_offset=` and `mem_sleep_default=`.
5. `cat /sys/kernel/security/lockdown`. Kernel lockdown, often turned on by Secure Boot, blocks hibernation. `[none]` means it does not.
6. The last attempts: `journalctl -b -1 -k | grep -E 'PM:|hibernation'` and `journalctl -u systemd-hibernate.service`.

---

### s2idle or S3

On some older desktop boards S3 sleep never wakes: the screens go dark, the pump stops, and no key or power button starts the board again, so only a power cut ends it. Before a power cut, confirm with the owner what the machine looked like, because a hard cut can reset firmware settings.

Workaround: make s2idle the default with `mem_sleep_default=s2idle` on the kernel command line, in `/etc/default/limine` as [boot-limine.md](../system/boot-limine.md) describes. Check after the reboot that `/sys/power/mem_sleep` shows `[s2idle] deep`. The cost: s2idle uses more power while asleep and the case lights can stay on. A firmware update can fix S3, which the owner decides on.

Seen on one host: in s2idle the real time clock alarm did not wake the machine. Do not rely on a timed wake from s2idle before testing it.

---

### Hibernation with a swap file beside zram

CachyOS swaps to zram, which is compressed RAM. Hibernation needs a swap area on disk for the image, and systemd hibernates only into a swap area that is active, because `read_swap_entries` in `src/shared/hibernate-util.c` reads `/proc/swaps`. Three measured problems shape the setup:

1. Making the image frees memory by swapping out. With zram at the higher priority the pages went into zram, which is still RAM, and hibernation failed with `Image allocation is ... pages short`. So the swap file goes on with the highest priority and zram is emptied into it before the image is made.
2. Emptying zram took about a minute, and the CachyOS stop limit of 10 seconds (`DefaultTimeoutStopSec=10s` in `/usr/lib/systemd/system.conf.d/00-timeout.conf`) killed it. So the hibernate service gets longer limits.
3. After resume, turning the swap file off took minutes and held up the desktop and the network. So it runs in the background.

Size the swap file at about 1.5 times RAM, because it holds the zram contents and the compressed image at once. A file the size of RAM failed with `No space left on device`. On btrfs create it with `sudo btrfs filesystem mkswapfile --size <n>g <path>` in a subvolume that is in no snapshot, and read the resume offset with `sudo btrfs inspect-internal map-swapfile -r <path>`. The kernel command line then carries `resume=UUID=<btrfs filesystem uuid> resume_offset=<offset>`.

The drop-in, `/etc/systemd/system/systemd-hibernate.service.d/override.conf`, with the same file for `systemd-suspend-then-hibernate.service.d` and any other sleep mode that hibernates:

```ini
[Service]
Environment="SYSTEMD_BYPASS_HIBERNATION_MEMORY_CHECK=1"
TimeoutStartSec=15min
TimeoutStopSec=15min
ExecStartPre=-/usr/bin/systemctl stop swapfile-off.service
ExecStartPre=/bin/sh -c 'grep -q "^<swapfile>[[:space:]]" /proc/swaps || /usr/bin/swapon -p 32767 <swapfile>'
ExecStartPre=/bin/sh -c '! grep -q "^/dev/zram0[[:space:]]" /proc/swaps || /usr/bin/swapoff /dev/zram0'
ExecStopPost=-/bin/sh -c 'grep -q "^/dev/zram0[[:space:]]" /proc/swaps && exit 0; /usr/bin/udevadm settle; for i in 1 2 3 4 5; do grep -qx 0 /sys/block/zram0/disksize && break; echo 1 > /sys/block/zram0/reset || sleep 1; done; /usr/bin/systemctl reset-failed systemd-zram-setup@zram0.service; /usr/bin/systemctl start --no-block dev-zram0.swap'
ExecStopPost=-/usr/bin/systemd-run --no-block --collect --unit=swapfile-off /usr/bin/swapoff <swapfile>
```

1. systemd's `ENVIRONMENT.md`: `SYSTEMD_BYPASS_HIBERNATION_MEMORY_CHECK=1` makes it "report that hibernation is available even if the swap devices do not provide enough room for it". It is needed because the swap file is off until the service starts.
2. `swapoff /dev/zram0` also resets zram, and systemd does not create it again after resume. Restarting only `dev-zram0.swap` failed when the reset hit "Device or resource busy", so the line after resume resets the device itself, clears the failed setup unit and starts the swap unit again.
3. The first line stops a background `swapfile-off` that is still running, because an interrupted swapoff leaves the file on.
4. Check after the first real hibernation: the machine resumes into the same boot, `cat /proc/swaps` shows zram back after a few seconds, and the swap file is gone after a few minutes.

Undo: remove both drop-ins, `sudo systemctl daemon-reload`.

---

### Things that block hibernation

| Symptom | Cause and fix |
|---|---|
| `/sys/power/disk` shows `[disabled]`, logind says `na` while one program runs | The kernel refuses while any secret memory is in use: `hibernation_available()` in `kernel/power/hibernate.c` requires `!secretmem_active()`. Find the program by quitting candidates one at a time. Seen with the Bitwarden Flatpak, whose override `flatpak override --user --env=SECURE_KEY_CONTAINER_BACKEND=mlock com.bitwarden.desktop` made hibernation work again, at the cost of the keys sitting in normal locked memory that can land in the image |
| "Device or resource busy" while freezing, a program stuck on a FUSE mount | A process waiting on a network or FUSE mount such as rclone cannot be frozen. Stop the mount before sleep with a unit ordered before `sleep.target`, and mount it again after |
| `swapon failed: Device or resource busy` on the next try | A swapoff killed by a stop timeout. Raise the limits as in the drop-in above |
| Resume fails with an NVIDIA error | See [nvidia-suspend-resume.md](nvidia-suspend-resume.md) |
| A full root filesystem | Hibernation and the desktop fail. Free space first, see the `arch-linux` skill on snapper limits |

---

### Suspend-then-hibernate

`systemctl suspend-then-hibernate` sleeps first and uses the real time clock alarm to wake and hibernate later. Where that alarm does not wake the machine from s2idle, it sleeps until a key press. A drop-in can make it hibernate at once, which keeps desktop buttons that ask for it useful. `/etc/systemd/system/systemd-suspend-then-hibernate.service.d/20-hibernate-directly.conf`:

```ini
[Service]
ExecStart=
ExecStart=/usr/lib/systemd/systemd-sleep hibernate
```

Measured on one host: a desktop widget's Hibernate button asked for suspend-then-hibernate, systemd-sleep performed a hibernate, and the machine resumed into the same boot.
