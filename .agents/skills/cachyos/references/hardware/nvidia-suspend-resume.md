# NVIDIA Suspend and Resume

Contents:

- [Discover the sleep setup](#discover-the-sleep-setup)
- [Black screen after resume](#black-screen-after-resume)
- [Early KMS breaks hibernation](#early-kms-breaks-hibernation)
- [Video memory and the sleep services](#video-memory-and-the-sleep-services)

Read this when the screen stays black after sleep or hibernation on an NVIDIA card, before putting NVIDIA modules into the initramfs, and before enabling or disabling the NVIDIA sleep services. Kernel mode setting, KMS, means the driver sets the screen mode inside the kernel. Early KMS means it does so from the initramfs. The rules live in [SKILL.md](../../SKILL.md). Driver packaging is in [nvidia-driver.md](nvidia-driver.md), sleep and hibernation in general in [sleep-and-hibernation.md](sleep-and-hibernation.md).

The fixes ran on one host with the NVIDIA open kernel modules on a Turing card, CachyOS kernels, Plasma 6 on Wayland. Commands that were not executed are marked UNVERIFIED.

---

### Discover the sleep setup

Read-only:

1. Driver and parameters: `cat /proc/driver/nvidia/version` and `grep -E 'PreserveVideoMemoryAllocations|TemporaryFilePath|UseKernelSuspendNotifiers' /proc/driver/nvidia/params`.
2. The text console mode: `cat /sys/module/nvidia_drm/parameters/fbdev` prints `Y` or `N`.
3. Options files: `ls /etc/modprobe.d/ /usr/lib/modprobe.d/` and `grep -r nvidia /etc/modprobe.d/`.
4. Is the driver in the initramfs: `lsinitcpio /boot/<initramfs> | grep -c nvidia`, the path read from the boot entry.
5. The sleep services: `systemctl is-enabled nvidia-suspend nvidia-hibernate nvidia-resume nvidia-suspend-then-hibernate`.
6. What happened at the last resume: `journalctl -k -b | grep -i -E 'NVRM|Xid|GSP|nvidia-modeset|PM:'`.

---

### Black screen after resume

Symptom: after sleep or hibernation the monitors stay black while the machine runs, and the kernel log shows `nvidia-modeset: ... Lost display notification`, then `GSP Timeout` and `Xid ... 119 ... GSP_RM_CONTROL`. Seen on one host on the 620 driver branch, also on two cold boots. It matches the open NVIDIA bug 1637, "Suspend from resume hangs forever with 620" (https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1637), and bug 1587, "620.73.04: GSP Timeout when going to S3 sleep mode". No fixed driver was known when this was written, so check both issues first.

Where it hangs: nvidia-drm redraws its own text console from its resume path. `nv_drm_suspend_resume` in `kernel-open/nvidia-drm/nvidia-drm-drv.c` calls `drm_fb_helper_set_suspend_unlocked(dev->fb_helper, 0)` on resume. With `fbdev=0` nvidia-drm makes no text console of its own, so that redraw never runs.

Workaround, a root step the owner runs after a snapshot, `/etc/modprobe.d/91-nvidia-drm-fbdev-off.conf`:

```text
options nvidia_drm fbdev=0
```

Then a reboot, and `cat /sys/module/nvidia_drm/parameters/fbdev` prints `N`. Evidence for it: one reporter in issue 1637 wrote "with `nvidia_drm.fbdev=0` I've had no hangs in 8 resumes, against 8 in 18 without it" (https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1637#issuecomment-7927485092). UNVERIFIED on the host that applied it until its next resume from hibernation is checked.

Side effects measured on that host:

1. The boot framebuffer driver simpledrm stays bound as `/dev/dri/card0`, with a fake connected output `Unknown-1`. Plasma shows it as an extra screen on top of the main monitor. That is expected with `fbdev=0`, not a fault. Limit KWin to the NVIDIA card, as the `kde-plasma` skill describes under displays.
2. Each login took about 12 seconds instead of 2 or 3, because the kernel logged `nvidia-drm ... Flip event timeout` on each head at the hand-over from the login screen.

Undo: remove the file and reboot. If the black screen comes back with the workaround in place, the next step is an older driver branch, which goes through `chwd` and the module packages, see [nvidia-driver.md](nvidia-driver.md).

---

### Early KMS breaks hibernation

With the NVIDIA modules in the initramfs, every resume from hibernation failed on one host with `nv_pmops_freeze [nvidia] returns -5` and `PM: hibernation: resume failed (-5)`. The driver loaded by the restore kernel is asked to freeze before the saved image takes over, and it does not handle that case. Open NVIDIA bug 1343, "Resume from hibernation always fails when the driver is in the initramfs: `nv_pm_notifier` does not handle `PM_RESTORE_PREPARE`" (https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1343). The Arch Wiki page "NVIDIA/Tips and tricks" agrees: "early KMS should not be used if hibernation is desired."

Fix: a separate mkinitcpio drop-in that removes the modules, because `chwd` rewrites its own `10-chwd*.conf` on every run. For example `/etc/mkinitcpio.conf.d/90-no-early-nvidia.conf`:

```bash
MODULES=(${MODULES[@]/#nvidia*/})
```

Then the owner rebuilds the initramfs, `sudo mkinitcpio -P`, and with Limine its hook rebuilds the entries. Check with `lsinitcpio` that no `nvidia` module is left.

Side effects:

1. The disk password prompt is drawn by simpledrm, and the NVIDIA driver loads after the switch to the real root.
2. A Plymouth theme with an end animation can hang forever on the spinner when the screen changes from simpledrm to nvidia-drm during that animation, Plymouth issue 346 (https://gitlab.freedesktop.org/plymouth/plymouth/-/work_items/346). On CachyOS the `cachyos-bootanimation` theme sets `UseEndAnimation=true` and the `cachyos` theme sets it to `false`, so switch to `cachyos`: `Theme=cachyos` under `[Daemon]` in `/etc/plymouth/plymouthd.conf`, then rebuild the initramfs. `plymouth-set-default-theme -R cachyos` writes the same file and starts the rebuild through `plymouth-update-initrd`, which on CachyOS runs `limine-mkinitcpio` when it exists and `mkinitcpio --allpresets` otherwise (read from the script). Fallback when it still hangs: remove `splash` from the kernel command line.

Putting the modules back into the initramfs breaks hibernation again while bug 1343 is open.

---

### Video memory and the sleep services

1. `NVreg_PreserveVideoMemoryAllocations=1` saves video memory across sleep, into the folder `NVreg_TemporaryFilePath` names. That folder needs room for the whole video memory and must survive the 30 day `/var/tmp` cleanup. A `tmpfiles.d` line keeps it, for example `d /var/tmp/nvidia-backup 0700 root root -` in `/etc/tmpfiles.d/nvidia-backup.conf`. Measured on one host: the cleanup deleted the folder and every hibernation failed until the line was added.
2. Since the 615 branch the driver uses kernel suspend notifiers by default, shown as `UseKernelSuspendNotifiers: 1` in `/proc/driver/nvidia/params`. In that mode `/proc/driver/nvidia/suspend` does not exist, and `nvidia-sleep.sh`, which the four `nvidia-*` sleep services run, does nothing. Enabling or disabling those services then changes nothing. UNVERIFIED for other branches, read the parameter first.
3. When notifiers are off, the services are needed, and the procfs interface must exist. Mixing the two leaves the driver refusing to suspend, as the log line `PreserveVideoMemoryAllocations module parameter is set. System Power Management attempted without driver procfs suspend interface` shows.
