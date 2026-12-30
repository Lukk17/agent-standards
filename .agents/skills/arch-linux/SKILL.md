---
name: arch-linux
description: 'Arch Linux administration: pacman, the AUR, upgrades, .pacnew, cleanup, btrfs, snapper, journal, network, audio. Use when the user says "pacman -Syu" or "no sound on HDMI". Not for CachyOS kernels, use `cachyos`.'
metadata:
  version: "1.2.0"
---

# Arch Linux Administration

How to change an Arch based system without leaving it half upgraded, without editing what a package owns, and without losing the way back. Generic Arch knowledge applies everywhere. Derivatives add their own layer, so check which one the machine runs before applying a recipe.

Written for Arch Linux rolling, pacman 7, PipeWire 1 with WirePlumber 0.5.

The commands that ran were run on one CachyOS host, and commands that were not executed are marked UNVERIFIED in the topic files.

| You are about to | Open |
|---|---|
| Install, remove, upgrade, downgrade or query a package | [pacman-discipline.md](references/packages/pacman-discipline.md) |
| Run `pacman -Syu`, or tell the owner to | [upgrade-preflight.md](references/packages/upgrade-preflight.md) |
| See a 404, "failed retrieving file", "unable to satisfy dependency", a missing `.so` | [partial-upgrade-and-404.md](references/packages/partial-upgrade-and-404.md) |
| Find `.pacnew` or `.pacsave` files | [pacnew.md](references/packages/pacnew.md) |
| Use paru, yay or makepkg, read a PKGBUILD, see "No module named build" | [aur-and-makepkg.md](references/packages/aur-and-makepkg.md) |
| Free disk space, run `scripts/cleanup-leftovers.sh`, remove orphans, prune caches | [orphans-and-cleanup.md](references/storage/orphans-and-cleanup.md) |
| Take a snapshot, set snapper limits, roll back a bad upgrade | [snapper-rollback.md](references/storage/snapper-rollback.md) |
| Add a btrfs subvolume, keep Docker out of snapshots, TRIM through LUKS | [btrfs-and-luks.md](references/storage/btrfs-and-luks.md) |
| Read a failed service, a slow boot, the journal, change a unit | [systemd-journal-triage.md](references/system/systemd-journal-triage.md) |
| Explain a crash, a segfault, a coredump | [crash-diagnosis.md](references/system/crash-diagnosis.md) |
| Edit any configuration file, use root, write a pacman hook | [config-safety.md](references/system/config-safety.md) |
| NetworkManager and Docker bridges, IPv6 on Docker, UFW | [network-and-firewall.md](references/system/network-and-firewall.md) |
| No sound, the wrong output, a volume that resets | [pipewire-wireplumber.md](references/audio/pipewire-wireplumber.md) |
| Mixer levels lost at boot, a jack that mutes another output | [alsa-mixer-paths.md](references/audio/alsa-mixer-paths.md) |
| HDMI sound names, a device number that moved, renaming a device, device order in the volume applet | [device-names-and-order.md](references/audio/device-names-and-order.md) |
| Call a change done | [checklist.md](references/checklist.md) |

---

### Machine facts

Machine-specific facts live in `MACHINE.md` next to the global `AGENTS.md`. Read it before acting. This skill holds no facts about any single machine.

For this skill they are the disks and mounts, volumes that must never be touched, the bootloader, the snapshot setup, custom fixes, and the change log. Where a topic file says to discover something, run the command, compare the answer with `MACHINE.md`, and report a disagreement rather than picking one silently.

---

### When not to activate

- CachyOS kernels, the v3 repositories, `chwd`, the NVIDIA module packages, Limine, `cachyos-settings`, sleep or hibernation, use `cachyos`
- Plasma panels, widgets, KWin, shortcuts, themes or konsave, use `kde-plasma`
- A shell script that happens to call pacman, use `bash` for the script itself

---

### Hard rules

1. Upgrade the whole system, then install. Never `pacman -Sy <pkg>` and never `pacman -Sy` alone.
2. The agent does not run `sudo`. Print the command with what it changes, and the owner runs it.
3. Snapshot before a risky change, using the snapshot tool `MACHINE.md` names.
4. Never edit a file a package owns. Override in `/etc` drop-ins or under `~`.
5. Read every PKGBUILD and `.install` file before building from the AUR.
6. Record every system change in the change log of `MACHINE.md`, with how to undo it.
7. Measure the live system before answering. Use `pacman -Qi`, `pacman -Ql`, `man`, and the offline Arch Wiki through `wiki-search` where `arch-wiki-lite` is installed, rather than memory.
