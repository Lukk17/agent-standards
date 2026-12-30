# Widget Data

How a Plasma 6 widget keeps data that must survive a layout reset, stores secrets in KWallet and runs local commands. The rules live in [SKILL.md](../../SKILL.md). The project layout and `metadata.json` are in [widget-basics.md](widget-basics.md).

Checked against the Plasma 6 sources and the KDE Frameworks 6 sources listed at the end, and the develop.kde.org widget pages. Commands that were not executed are marked UNVERIFIED.

---

### Data that must survive a reset

The applet configuration lives inside the panel layout file, so it goes away with the layout. Applying a Global Theme layout runs `ShellCorona::loadLookAndFeelDefaultLayout`, which deletes every group of `plasma-org.kde.plasma.desktop-appletsrc` (plasma-workspace 6 `shell/shellcorona.cpp`). Removing the widget and adding it again starts it empty, and a second copy of the widget has its own separate configuration.

| Keep in the applet configuration | Keep in an own settings file |
|---|---|
| Look of one copy: size, font, colors, what to show | User data that took effort to enter: accounts, lists, a chosen location |
| Values that may differ between a panel copy and a desktop copy | Values every copy should share |

For an own file, use a KConfig file named after the widget with `rc` at the end, such as `~/.config/weather-widgetrc`, read and written with `kreadconfig6` and `kwriteconfig6` through the executable engine below. Rules learned from a real widget that does this:

1. Read the value back after every write, and treat the write as failed unless the file holds the new value. The exit status is not a reliable sign. Measured here: `kwriteconfig6` on a new file in a read-only `XDG_CONFIG_HOME` exited 2, while that widget's own test image, on another KConfig 6 release, saw exit 0 in its read-only case.
2. Run both tools inside `timeout`. Measured here on KConfig 6: `kreadconfig6` with a read-only `XDG_CONFIG_HOME` never returned and was stopped by `timeout 5` with status 124.
3. Never put a user value into the command text. Pass it encoded, for example as base64 decoded inside the command with `base64 -d`, and check names against a strict pattern before building any command.
4. Read the file, apply the change, then write, so two copies do not undo each other. Read it again on a timer so a change in one copy shows in the others.
5. Migrate once: when the file has no value yet and the applet configuration has one, copy it into the file and leave the old copy untouched.
6. Never store a secret in the file. Secrets go to KWallet, below.

---

### Secrets in KWallet

Never put a key in `main.xml`, a settings file, a command line or a log. The applet configuration is plain text that backup tools and dotfile repositories copy.

Save the key from QML through the KWallet D-Bus API with the Plasma QML D-Bus module `org.kde.plasma.workspace.dbus` (plasma-workspace `components/dbus`, first released in Plasma 6.1). The installed interface `kf6_org.kde.KWallet.xml` (KWallet 6) has `openAsync(wallet, wId, appid, handleSession)`, answered by the `walletAsyncOpened` signal, then `writePassword(handle, folder, key, value, appid)` and `close`. Service `org.kde.kwalletd6`, path `/modules/kwalletd6`, both present on the verified host. The module is not described on the develop.kde.org widget pages, so treat it as UNVERIFIED as a stable API and set `X-Plasma-API-Minimum-Version` to the version you tested.

Read the key only inside the command that uses it, so it never enters plasmashell again. kwalletd6 gives a KWallet entry the Secret Service attributes `server` (the folder), `user` (the entry name) and `type` `plaintext` (KWallet 6 `src/runtime/kwalletd/secretserviceclient.cpp`), so `secret-tool` finds it. Send it to curl on standard input. The curl 8 manual: "Using @- makes curl read the header file from stdin."

```bash
key=$(timeout 10 secret-tool lookup server weather-widget user api.main type plaintext) && printf 'Authorization: Bearer %s\n' "$key" | timeout 25 curl --disable --fail-with-body --proto =https --max-redirs 0 --max-time 20 --max-filesize 1048576 -H @- https://api.example.org/v1/forecast
```

UNVERIFIED as written, the pattern runs in a real widget. Known limits: at save time the key passes once through plasmashell and the session bus, and KWallet protects keys from other users, not from programs running as the same user. Say both in the README.

---

### Running local commands

`Plasma5Support.DataSource` with `engine: "executable"` runs each source name as a shell command. In plasma5support 6 `src/dataengines/executable/executable.cpp`, the source name goes to `KProcess::setShellCommand`, and the result arrives in `onNewData` with the keys `exit code`, `exit status`, `stdout` and `stderr`.

```qml
import QtQuick
import org.kde.plasma.plasma5support as Plasma5Support

Plasma5Support.DataSource {
    id: runner
    engine: "executable"
    signal finished(string command, int exitCode, string stdout, string stderr)

    connectedSources: []
    onNewData: (sourceName, data) => {
        disconnectSource(sourceName)
        finished(sourceName, data["exit code"], data["stdout"], data["stderr"])
    }
    function run(command) {
        connectSource(command)
    }
}
```

Risks, each read from the same source file unless marked:

1. The command is shell code running as the user with plasmashell's environment. Any user text inside it can run other commands. Quote every value in single quotes, or encode it, and validate it first.
2. The command text is in the process list, readable by every user on the machine, while it runs. No secret goes into it.
3. The engine never writes to the process, so it has no standard input. A secret cannot be handed in, it has to be read inside the command.
4. There is no time limit and the whole output is read into memory. Wrap every command in `timeout` and cap the output size.
5. One command string is one source. Requesting the same string while it runs starts no second process. Disconnect the source after `onNewData`, or it stays connected.
6. `plasmoids.knsrc` carries `ContentWarning=Executables`, so the store and Get New Widgets treat widgets as code that can run programs. Say in the store description which programs the widget runs.

---

### Sources

| Source | Version | Used for |
|---|---|---|
| https://invent.kde.org/documentation/develop-kde-org, `content/docs/plasma/widget/` (setup, configuration, porting_kf6, testing, properties) | master | metadata keys, PlasmoidItem, config pages, testing tools |
| https://invent.kde.org/frameworks/kwallet | KDE Frameworks 6 | Secret Service attributes |
| https://invent.kde.org/plasma/plasma5support | Plasma 6 | executable engine |
| https://invent.kde.org/plasma/plasma-workspace | Plasma 6 | layout reset, QML D-Bus module, `plasmoids.knsrc` |
