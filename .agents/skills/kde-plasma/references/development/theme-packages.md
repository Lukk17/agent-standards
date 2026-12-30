# Theme Packages

Contents:

- [Icon themes](#icon-themes)
- [Global Theme package](#global-theme-package)
- [The layout script](#the-layout-script)
- [Backup, apply, undo](#backup-apply-undo)
- [Sources](#sources)

How to make an icon theme and a Plasma 6 Global Theme that selects the theme pieces, and how to back up, apply and undo a theme. The rules live in [SKILL.md](../../SKILL.md). Proving a theme before anyone installs it, and the Plasma Style, color scheme and style forks, are in [theme-styles.md](theme-styles.md). Listing installed themes is in [theming.md](../desktop/theming.md).

Checked against the Plasma 6 sources and the KDE Frameworks 6 sources listed at the end, and the develop.kde.org theme pages. Commands that were not executed are marked UNVERIFIED.

---

### Icon themes

The freedesktop icon theme specification, key `Inherits`: "If an icon name is not found in the current theme, it is searched for in the inherited theme (and recursively in all the inherited themes). If no theme is specified, implementations are required to add the "hicolor" theme to the inheritance tree."

1. A theme that changes only some icons ships only those and inherits the rest, for example `Inherits=breeze-dark,hicolor`. Breeze Dark itself has `Inherits=breeze,hicolor` (measured in the installed `index.theme`).
2. Inherited themes are searched only for names the theme lacks. When an icon is replaced, remove every other copy of that name in all size folders of the theme, or a fixed-size copy can still be picked. Inferred from the lookup order in the specification.
3. List every new folder in `Directories` and give it its own section in `index.theme`.

---

### Global Theme package

```text
org.example.glass/
  metadata.json
  contents/defaults
  contents/colors
  contents/layouts/org.kde.plasma.desktop-layout.js
  contents/previews/preview.png
```

`metadata.json` carries `"KPackageStructure": "Plasma/LookAndFeel"`. The file names inside `contents/` are the definitions in plasma-workspace 6 `shell/packageplugins/lookandfeel/lookandfeel.cpp`.

`contents/defaults` names the pieces, one group per target file and group:

```ini
[kdeglobals][KDE]
widgetStyle=Glass

[kdeglobals][General]
ColorScheme=Glass

[kdeglobals][Icons]
Theme=glass

[plasmarc][Theme]
name=glass-example

[kcminputrc][Mouse]
cursorTheme=breeze_cursors

[kwinrc][org.kde.kdecoration2]
library=org.example.glass
theme=Glass
```

What applying does, read in plasma-workspace 6:

1. Each value is written to `~/.config/kdedefaults/<file>`, and the user's own value of the same key in `~/.config/<file>` is removed (`klookandfeelmanager.cpp`). The theme id goes to `~/.config/kdedefaults/package`.
2. A file the package lacks comes from `org.kde.breeze.desktop` (`lookandfeel.cpp`). A package with no splash screen therefore switches the splash to the Breeze one.
3. A color scheme named in `defaults` is found by a changed form of its name (`colorSchemeFile`, `klookandfeelmanager.cpp`). Ship the scheme as `contents/colors` so the right one is used.

---

### The layout script

plasmashell runs `contents/layouts/org.kde.plasma.desktop-layout.js`, and `org.kde.plasma.desktop-prelayout.js` before it when present (`shell/shellcorona.cpp`). The script uses the scripting API in [panels-and-widgets.md](../desktop/panels-and-widgets.md).

Applying a layout deletes all panels and desktop widgets. `ShellCorona::loadLookAndFeelDefaultLayout` deletes every group of `plasma-org.kde.plasma.desktop-appletsrc` and loads again (`shellcorona.cpp`). Panels, desktop widgets, their settings and the wallpaper settings are gone, and only what the script builds comes back. A layout runs only on request: `plasma-apply-lookandfeel` adds it only with `--resetLayout` (`kcms/lookandfeel/tool/lnftool.cpp`), or when the layout box is ticked in System Settings.

1. Check `knownWidgetTypes` before `addWidget`. A plugin that is not installed does not fail, it becomes a placeholder showing "Could not find requested component" (libplasma `src/plasma/pluginloader.cpp`).
2. Put no personal data in the script: no account lists, e-mail addresses, recent files or usage history. Widgets start empty, and the user's own settings come back from the backup.
3. Make no wallpaper choice unless that is the point of the theme. Plasma sets its default wallpaper after the reset.

---

### Backup, apply, undo

Read the current Global Theme and keep the name for the undo:

```bash
kreadconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage
```

Save and export a konsave profile, see [konsave.md](../desktop/konsave.md), with today's date in place of `<YYYYMMDD>`:

```bash
konsave -s before-glass-<YYYYMMDD> -f
```

```bash
konsave -e before-glass-<YYYYMMDD> -d ~
```

Check the profile really holds the layout file. konsave 2 catches its own errors and writes them to `~/.cache/konsave_log.txt` (`konsave/funcs.py`), and a real theme set measured exit status 0 for a failed save in a container:

```bash
test -f ~/.config/konsave/profiles/before-glass-<YYYYMMDD>/configs/plasma-org.kde.plasma.desktop-appletsrc
```

Apply the look only, or the look and the layout. `lookandfeeltool` is a link to `plasma-apply-lookandfeel` (measured). UNVERIFIED, these change the session:

```bash
plasma-apply-lookandfeel --apply org.example.glass
```

```bash
plasma-apply-lookandfeel --apply org.example.glass --resetLayout
```

Undo in this order. The konsave 2 KDE file list (`konsave/conf_kde.yaml`) does not include `~/.config/kdedefaults`, where the Global Theme wrote its values, so the previous Global Theme goes back first. The same theme set measured this order in a container. UNVERIFIED here:

```bash
plasma-apply-lookandfeel --apply org.kde.breezedark.desktop
```

```bash
konsave -a before-glass-<YYYYMMDD>
```

```bash
systemctl --user restart plasma-plasmashell
```

---

### Sources

| Source | Version | Used for |
|---|---|---|
| https://invent.kde.org/plasma/libplasma | Plasma 6 | selectors, `plasmarc` keys and defaults, element use, missing widget placeholder |
| https://invent.kde.org/plasma/plasma-workspace | Plasma 6 | desktop widget blur, Global Theme apply, layout reset, color applier |
| https://invent.kde.org/plasma/kwin | Plasma 6, and the contrast effect removal through the GitLab API | blur capability, blur color matrix, contrast effect removal, decoration page |
| https://invent.kde.org/frameworks/kpackage | KDE Frameworks 6 | package listing by `KPackageStructure` |
| https://invent.kde.org/documentation/develop-kde-org, `content/docs/plasma/theme/` | master | folder meanings, `plasmarc` |
| https://specifications.freedesktop.org/icon-theme/latest/ | latest | `Inherits` and hicolor |
| https://github.com/Prayag2/konsave | 2 | file list, error handling |
