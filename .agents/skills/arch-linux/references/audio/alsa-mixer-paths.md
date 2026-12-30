# ALSA Mixer Paths

Read this when an onboard output is muted or quiet after every boot, or when plugging one jack mutes another output. ALSA is the kernel sound layer. The ALSA Card Profile, ACP for short, is the part of PipeWire that picks the ports of a card and sets its mixer controls for each port. The rules live in [SKILL.md](../../SKILL.md). The general audio stack is in [pipewire-wireplumber.md](pipewire-wireplumber.md).

The fix ran on one host with an onboard HDA codec, PipeWire 1 and WirePlumber 0.5. Commands that were not executed are marked UNVERIFIED.

---

### The cause

Each ACP port activates a path file under `/usr/share/alsa-card-profile/mixer/paths/`, and that file sets every mixer control it names each time the port or profile becomes active. A stock path can switch off a control that a board actually routes a jack through. Measured on one host: the stock Line Out path set `[Element Headphone]` to `switch = off` and `volume = off`, while the board passed the rear green jack through the Headphone control, so the output went silent or quiet after every boot.

Read the path that is active, read-only:

1. `wpctl inspect <sink-id>` and `pactl list sinks` show the active port, for example `analog-output-lineout`.
2. `grep -n -A3 '^\[Element' /usr/share/alsa-card-profile/mixer/paths/<port>.conf` shows what the path does to each control.
3. `amixer -c <card name> sget '<control>'` shows the live value after a boot.

---

### Two fixes that do not last

1. `api.alsa.soft-mixer = true`. The `pipewire-props` manual says it "will disable the hardware mixer for volume control and mute", and then: "The hardware mixer will still be used to mute unused audio paths in the device." So the path keeps muting the control, and the hardware level stays wherever it was saved, which can be very low. Do not use it for this problem.
2. `sudo alsactl store`. `alsa-restore.service` saves the mixer state again at every shutdown, after the path has muted the control, so the stored state is overwritten on the next shutdown.

---

### The fix: override the path file

The `pipewire-props` manual, section on ACP: "For ACP, PipeWire looks for the profile configuration files under ~/.config/alsa-card-profile, /etc/alsa-card-profile" and the packaged folder, and "It is possible to override individual files locally by putting a modified copy into the ACP directories under ~/.config or /etc."

1. Copy the stock path: `mkdir -p ~/.config/alsa-card-profile/mixer/paths` and `cp /usr/share/alsa-card-profile/mixer/paths/<port>.conf ~/.config/alsa-card-profile/mixer/paths/`.
2. In the copy, change only the element that mutes the jack, for example `switch = on` and `volume = zero` (the option list at the top of `analog-output.conf.common` says `on` means "always to on" and `zero` means "always set it to 0 dB") under `[Element <control>]`.
3. Make each `.include` line in the copy absolute, such as `.include /usr/share/alsa-card-profile/mixer/paths/analog-output.conf.common`, so the copy still finds the shared part. UNVERIFIED whether a relative include also resolves from `~/.config`. The host used the absolute form.
4. Keep the port fixed so jack detection does not switch to another path, in a WirePlumber drop-in that matches only this card, for example `~/.config/wireplumber/wireplumber.conf.d/51-<card>.conf`:

```text
monitor.alsa.rules = [
  {
    matches = [ { device.name = "<alsa_card.name-from-wpctl-inspect>" } ]
    actions = {
      update-props = {
        api.acp.auto-port = false
      }
    }
  }
]
```

5. Restart the audio services, which the owner approves because it interrupts sound: `systemctl --user restart wireplumber pipewire pipewire-pulse`.
6. Check with `amixer -c <card name> sget '<control>'` that the control is on and at the level you set, then reboot once and check again.

`api.acp.auto-port`, from the same manual: "Automatically select the highest priority port that is available". WirePlumber normally handles ports itself, so this setting matters only where the card would otherwise move to another port on a jack event. Leave `api.alsa.soft-mixer` out.

---

### After a package update

The copy does not follow upstream changes. After `alsa-card-profiles` updates, compare the copy with the new stock file with `diff`, and carry any new upstream change into the copy. Record the copy and why it exists in `MACHINE.md`, because nothing else tells the next agent it is there.
