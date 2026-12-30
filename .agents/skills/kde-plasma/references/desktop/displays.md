# Displays

Read this before changing monitors, scales or positions, when Plasma shows a screen that is not there, or to run KWin on one graphics card only. The rules live in [SKILL.md](../../SKILL.md). Snapshot first as [safety.md](safety.md) says.

Measured on one host with Plasma 6 and KWin 6 on Wayland, an NVIDIA card and three monitors. Commands that were not executed are marked UNVERIFIED.

---

### Read the layout

Read-only:

1. `kscreen-doctor -o` lists each output with its connector name, mode, scale, position, priority and HDR state. Priority 1 is the primary monitor.
2. `ls /sys/class/drm/` lists the connectors per card, such as `card1-DP-1`, and `cat /sys/class/drm/card1-DP-1/status` says whether a monitor is connected.
3. `edid-decode /sys/class/drm/<connector>/edid` names the monitor behind a connector. Use it rather than guessing from the cable.

Each connector name belongs to one physical socket on the card, so moving a cable changes the name the monitor shows under.

---

### kwinoutputconfig.json

KWin keeps its monitor settings in `~/.config/kwinoutputconfig.json`: a list of output entries, each tied to a monitor by its EDID identity, and a list of setups that say which entries were used together. Measured on one host: when a cable moved to another socket, KWin kept the same entry for that monitor and only changed its connector name, so scale and position stayed. Old entries for monitors no longer connected stay in the file.

1. Change monitors with `kscreen-doctor` or the display settings page, never by editing the file while KWin runs. KWin writes it itself. UNVERIFIED whether a hand edit is merged or overwritten.
2. To see what it holds, read it with a JSON tool, for example `python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(len(d))' ~/.config/kwinoutputconfig.json`, then print the parts you need.
3. Back it up with the other files in [safety.md](safety.md) before any display change.

---

### A screen that is not there

Symptom: Plasma shows an extra screen, often on top of the main monitor with a second panel or dock, and `kscreen-doctor -o` lists an output such as `Unknown-1` with no monitor name. Cause, measured on one host: the boot framebuffer driver simpledrm stayed bound as a second DRM card next to the NVIDIA card and offered one fake output. That is expected when the NVIDIA driver runs with `nvidia_drm fbdev=0`, which the `cachyos` skill covers. Check with `ls /sys/class/drm/` for two cards and `cat /sys/class/drm/card0-*/status`.

Fix: tell KWin which card to use, below. Do not disable or hide the output in the display settings, because the fake output comes back with a new setup.

---

### KWin on one graphics card

KWin reads the variable `KWIN_DRM_DEVICES`, a list of DRM device paths separated by colons. Read in the KWin 6 source (`src/core/gpumanager.cpp` and `src/backends/drm/drm_backend.cpp`): it splits the list on colons that are not escaped with a backslash, and compares canonical paths. A stable path is the card's `by-path` link, which contains colons of its own, so they must be escaped.

1. Find the link of the wanted card: `ls -l /dev/dri/by-path/`, and match the PCI address with `lspci -nn | grep -E 'VGA|3D'`.
2. Write `~/.config/environment.d/70-kwin-<card>-only.conf` with one line, the value in single quotes:

```text
KWIN_DRM_DEVICES='/dev/dri/by-path/pci-0000\:<bus>\:<slot>.<function>-card'
```

3. Check the quoting before logging out. The user environment generator prints the value in shell quoting:

```bash
/usr/lib/systemd/user-environment-generators/30-systemd-environment-d-generator | grep KWIN
```

It must print each colon as `\\:` inside double quotes. Measured: single or double quotes in the file keep the backslashes, while the same value with no quotes comes out as `pci-0000:<bus>:<slot>`, which KWin splits into three wrong paths.

4. The owner logs out and in. Check: `journalctl --user -b | grep 'KWIN environment variables'` shows the variable, and `kscreen-doctor -o` no longer lists the fake output.

Undo: remove the file, then log out and in.

---

### Do not

1. Do not edit `kwinoutputconfig.json` or `kwinrc` output keys while KWin runs.
2. Do not limit KWin to a card by its `/dev/dri/card<N>` name. The number can change between boots, while the `by-path` link follows the PCI address. Inferred from how the kernel numbers cards in probe order, high confidence.
3. Do not move cables to fix a software problem. Name the monitor by its EDID and fix the setting.
