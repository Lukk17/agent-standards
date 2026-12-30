# Global Shortcuts

The file is `~/.config/kglobalshortcutsrc`, with one group per component such as `kwin`, `plasmashell`, `ksmserver`, `mediacontrol` and `org_kde_powerdevil`, plus a group for each application that registered shortcuts. List the groups with `grep '^\[' ~/.config/kglobalshortcutsrc`. The rules live in [SKILL.md](../../SKILL.md).

---

### Line format

Verified by reading the file on one host:

```ini
Edit Tiles=Meta+T,Meta+T,Toggle Tiles Editor
Expose=Ctrl+F9\tMeta+F9,Ctrl+F9\tMeta+F9,Toggle Present Windows (Current desktop)
Cycle Overview=none,none,Cycle through Overview and Grid View
```

The fields are the active keys, the default keys, and the friendly name. Several keys for one action are separated by a literal tab written as `\t`, and `none` means unbound.

---

### Read

Verified, read-only:

```bash
kreadconfig6 --file kglobalshortcutsrc --group kwin --key "Edit Tiles"
```

```bash
grep -n 'Overview' ~/.config/kglobalshortcutsrc
```

The live registry is on D-Bus, service `org.kde.kglobalaccel`, path `/kglobalaccel`, with methods `allComponents`, `shortcutKeys(actionId)`, `setShortcutKeys(...)` and `getGlobalShortcutsByKey(key)`. On the verified host `qdbus6` could not print some return values without `--literal`, so reading the file is simpler for lookups.

---

### Change a shortcut

Preferred: System Settings, Keyboard, Shortcuts, because it asks kglobalaccel to re-register the binding.

Scripted route, UNVERIFIED:

1. Snapshot, see [safety.md](safety.md).
2. Check the key is free: `grep -n 'Meta+W' ~/.config/kglobalshortcutsrc`.
3. Write the line: `kwriteconfig6 --file kglobalshortcutsrc --group kwin --key "Overview" "Meta+W,Meta+W,Toggle Overview"`.
4. kglobalaccel reads the file at startup, so a running session may ignore the edit. Log out and in, or restart its user unit after confirming the name with `systemctl --user list-units 'plasma-*'`.

A shortcut that launches a program is a `.desktop` file under `~/.local/share/applications` with an `X-KDE-Shortcuts=` key, which kglobalaccel picks up. UNVERIFIED.

---

### A KWin shortcut that stopped working

Symptom: KWin shortcuts such as moving a window to another monitor do nothing, while the lines in `kglobalshortcutsrc` are unchanged. Check, read-only:

```bash
qdbus6 org.kde.kglobalaccel /component/kwin org.kde.kglobalaccel.Component.isActive
```

`false` means kglobalaccel switched the whole KWin component off. Seen on one host after a second `kwin_wayland`, started for a test on the same session bus, exited: proven in an isolated test that the ending copy turns off the shortcuts of the running one. Another nested KWin, such as a test or a screenshot tool that starts one, can do the same. Inferred, medium confidence.

Repair without a logout: call `setShortcutKeys(actionId, keys, flags)` on `org.kde.kglobalaccel` `/kglobalaccel` once for every KWin action, with the keys `shortcutKeys(actionId)` returns for it and flags `2`. `allActionsForComponent` lists the actions, `qdbus6 org.kde.kglobalaccel /kglobalaccel` shows the three signatures, and the key lists have the D-Bus type `a(ai)`, which `qdbus6` cannot pass, so the call needs a D-Bus library. Measured on one host: after it `isActive` was `true`, every action kept its keys, and the file did not change. A logout and login also restores the shortcuts.

Snapshot `~/.config/kglobalshortcutsrc` first, see [safety.md](safety.md). Then run this with `python3`, which needs the PyGObject bindings:

```python
from gi.repository import Gio, GLib
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
def call(method, args, rtype):
    return bus.call_sync('org.kde.kglobalaccel', '/kglobalaccel', 'org.kde.KGlobalAccel', method, args, GLib.VariantType(rtype), 0, -1, None).unpack()[0]
for a in call('allActionsForComponent', GLib.Variant('(as)', (['kwin', '', 'KWin', ''],)), '(aas)'):
    keys = call('shortcutKeys', GLib.Variant('(as)', (a,)), '(a(ai))')
    call('setShortcutKeys', GLib.Variant('(asa(ai)u)', (a, keys, 2)), '(a(ai))')
```

Then run the `isActive` check again and expect `true`. The read part of this script (`allActionsForComponent` and `shortcutKeys`) was run read-only on one host. The `setShortcutKeys` line was not run in this exact form, so the script as a whole is UNVERIFIED.

Prevention: test another KWin only inside `bwrap` with `--tmpfs $XDG_RUNTIME_DIR` and `dbus-run-session`, so it gets its own runtime folder and session bus and cannot reach the running session's kglobalaccel. UNVERIFIED as a ready command, because the full `bwrap` line was not recorded.

