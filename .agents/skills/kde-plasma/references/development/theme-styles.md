# Theme Styles

Contents:

- [Prove it before anyone installs it](#prove-it-before-anyone-installs-it)
- [The pieces](#the-pieces)
- [Plasma Style package](#plasma-style-package)
- [Which folder Plasma uses](#which-folder-plasma-uses)
- [Which pieces each part draws](#which-pieces-each-part-draws)
- [plasmarc and the contrast effect](#plasmarc-and-the-contrast-effect)
- [Color schemes](#color-schemes)
- [Application style and window decoration forks](#application-style-and-window-decoration-forks)
- [Sources](#sources)

How to make the look of a Plasma 6 theme safely: a Plasma Style, a color scheme, and an application style or window decoration fork. The rules live in [SKILL.md](../../SKILL.md). Icon themes, the Global Theme that selects the pieces, and applying a theme are in [theme-packages.md](theme-packages.md). Listing and applying installed themes, and where user themes go, is in [theming.md](../desktop/theming.md).

Checked against the Plasma 6 sources and the KDE Frameworks 6 sources listed at the end, and the develop.kde.org theme pages. Commands that were not executed are marked UNVERIFIED.

---

### Prove it before anyone installs it

The owner's rule: no trial and error on the user's desktop. One proven attempt, not a series of guesses.

1. Read the source for exactly which file Plasma loads in this case: the folder selector, the element prefix, the fallback theme. The sections below give the rules for Plasma 6.
2. Render the result in an isolated session that matches the real setup: the same Plasma version, Wayland, KWin blur on, no host folder mounted, a throwaway home.
3. State what is verified and what is not. If the result cannot be proven, say so instead of asking the user to test it.
4. Print every command the user must run, and the undo for each, in code blocks in the same reply.
5. Take the backup under "Backup, apply, undo" in [theme-packages.md](theme-packages.md#backup-apply-undo) before anything is applied.

A render recipe, UNVERIFIED as a whole: a container with plasma-workspace and KWin from a pinned Arch Linux Archive date, the theme copied into the throwaway `~/.local/share`, `kwin_wayland --virtual --width 1920 --height 1080` with plasmashell or `plasmawindowed <widget id>` inside it, and a screenshot taken in the container. `kwin_wayland --virtual` exists in KWin 6 (measured from `--help`), and a real theme set measured its layout with one and two KWin virtual outputs in such a container. Whether the blur renders on the virtual output was not checked. If the blur cannot be rendered, say that the glass look itself is unproven.

---

### The pieces

| Piece | Package type or form | Selected by |
|---|---|---|
| Plasma Style | KPackage `Plasma/Theme`, folder in `plasma/desktoptheme/` | `plasmarc` `[Theme] name` |
| Color scheme | `<Name>.colors` in `color-schemes/` | `kdeglobals` `[General] ColorScheme` |
| Application style | Qt style plugin under `/usr/lib/qt6/plugins/styles/` | `kdeglobals` `[KDE] widgetStyle` |
| Window decoration | KDecoration3 plugin under `/usr/lib/qt6/plugins/org.kde.kdecoration3/` | `kwinrc` `[org.kde.kdecoration2]` `library` and `theme` |
| Icons | folder with `index.theme` in `icons/` | `kdeglobals` `[Icons] Theme` |
| Cursors | folder with `index.theme` and `cursors/` in `icons/` | `kcminputrc` `[Mouse] cursorTheme` |
| Global Theme | KPackage `Plasma/LookAndFeel`, folder in `plasma/look-and-feel/` | `plasma-apply-lookandfeel` |

The group names are the ones `KLookAndFeelManager` writes (plasma-workspace 6 `libklookandfeel/klookandfeelmanager.cpp`). The decoration group is still called `org.kde.kdecoration2`. Compiled pieces (style and decoration) live under `/usr/lib`, so they ship only in a distribution package, never as a hand copy.

---

### Plasma Style package

```text
glass-example/
  metadata.json
  plasmarc
  colors
  dialogs/background.svg
  widgets/background.svg
  widgets/panel-background.svg
  widgets/tooltip.svg
  translucent/dialogs/background.svg
  translucent/widgets/background.svg
  translucent/widgets/panel-background.svg
  solid/dialogs/background.svg
  opaque/dialogs/background.svg
```

1. `metadata.json` needs `"KPackageStructure": "Plasma/Theme"` beside `KPlugin` with `Id`, `Name`, `Version` and `License`. KPackage lists a package only when that key matches the requested type (KPackage 6 `src/kpackage/packageloader.cpp`), so without it `kpackagetool6 --type Plasma/Theme --list` does not show the style.
2. `plasmarc` holds the theme settings. libplasma reads it first and falls back to `metadata.desktop` (`src/plasma/private/theme_p.cpp`).
3. `colors` is optional. When present, Plasma parts use it instead of the system color scheme (`theme_p.cpp`).
4. A fork keeps every original file and changes only what it must, with a CHANGES file naming each change and its date, as the GPL asks of modified files.

---

### Which folder Plasma uses

libplasma picks a selector folder (`theme_p.cpp`):

| Situation | Folder tried first |
|---|---|
| Compositing on and the blur effect available | `translucent/` |
| Compositing on, no blur effect | none, the top-level files |
| X11 without compositing | `opaque/` |

On Wayland "blur effect available" means KWin announced the blur capability of the background effect protocol (libplasma `src/plasma/private/blureffectwatcher.cpp`). KWin 6 announces it when its blur effect loads and withdraws it when the effect unloads (`src/plugins/blur/blur.cpp`). The develop.kde.org Theme Elements page still says the translucent folder is used "when the KWin Background Contrast effect is enabled". That is outdated for Plasma 6, the source checks blur. The X11 path was not checked.

KSvg looks for the whole file in the selector folder and uses the top-level file only when the selector folder has none (KSvg 6 `src/ksvg/private/imageset_p.cpp`). It replaces the file, it does not merge elements. So with blur on, an edit to `widgets/background.svg` changes nothing while `translucent/widgets/background.svg` exists. Change both copies, or check which one is loaded before you edit.

`solid/` is a prefix, not a selector: a dialog or window that asks for a solid background loads `solid/dialogs/background` (libplasma `src/plasmaquick/plasmawindow.cpp`, `src/plasmaquick/dialog.cpp`). The develop.kde.org page gives the example of a panel with adaptive opacity next to a maximized window.

---

### Which pieces each part draws

| Part | File and elements |
|---|---|
| Desktop widget with a standard background | `widgets/background`, `blurred-` elements when the file has them |
| Desktop widget with a translucent background | `widgets/translucentbackground` |
| Plasma menus, popups, drawers and dialogs from Plasma Components | `widgets/background`, the normal elements |
| Panel popups and other Plasma windows | `dialogs/background` |
| Panels | `widgets/panel-background` |
| Tooltips | `widgets/tooltip`, `solid/widgets/tooltip` |

Desktop widgets: plasma-workspace 6 `components/containmentlayoutmanager/qml/BasicAppletContainer.qml` uses the prefix `blurred` when the widget has a standard background and the file has `blurred-` elements, and `blurred-mask-` elements as the mask. plasmashell then blurs the wallpaper itself in QML, so this blur does not come from KWin. Plasma Components `Menu.qml`, `Popup.qml`, `Dialog.qml` and `Drawer.qml` use `widgets/background` with no prefix (libplasma `src/declarativeimports/plasmacomponents3/Menu.qml`). So a style can make desktop widgets more see-through by changing only the `blurred-` elements and keep menus readable with the normal ones.

---

### plasmarc and the contrast effect

```ini
[ContrastEffect]
enabled=false
contrast=1
intensity=1
saturation=1

[BlurBehindEffect]
enabled=true

[AdaptiveTransparency]
enabled=true

[Settings]
FallbackTheme=breeze
```

| Key | Default when missing | Source |
|---|---|---|
| `[ContrastEffect] enabled` | false | `theme_p.cpp` |
| `contrast` | 0.45 on a dark background color, 0.3 on a light one | `src/plasma/theme.cpp` |
| `intensity` | 0.6 dark, 1.4 light | `theme.cpp` |
| `saturation` | 1.7 | `theme.cpp` |
| `[BlurBehindEffect] enabled` | true | `theme_p.cpp` |
| `[AdaptiveTransparency] enabled` | false | `theme_p.cpp` |
| `[Settings] FallbackTheme` | none | `theme_p.cpp` |

KWin removed its contrast effect in Plasma 6.5, in the KWin change "Remove the contrast effect", message "main parts are inside blur right now". Since then the blur effect applies one fixed color matrix, with the saturation from `kwinrc` `[Effect-blur] Saturation` (default 150, meaning 1.5) and contrast 1.0 (`src/plugins/blur/blur.cpp`, `src/plugins/blur/blur.kcfg`). libplasma still sends the style's contrast values to the compositor (`plasmawindow.cpp`, `dialog.cpp`), and no code in the KWin sources reads them. Inferred, high confidence: on 6.5 and later `[ContrastEffect]` no longer changes panels and popups.

It still changes desktop widgets. `BasicAppletContainer.qml` applies `backgroundContrast - 1.0` and `backgroundSaturation - 1.0` to plasmashell's own wallpaper blur, whatever `enabled` says. With the missing-key defaults that is a darker, stronger colored blur. `contrast=1` and `saturation=1` give a neutral blur of the real wallpaper.

---

### Color schemes

A `.colors` file is a KConfig file. A color with a fourth value carries alpha, for example `[Colors:Window] BackgroundNormal=49,49,58,128` for a window background about 50 percent see-through.

1. The application style decides whether that alpha does anything. A Darkly based style makes the window translucent and asks KWin for blur when the Window color alpha is below 255 (`Helper::shouldWindowHaveAlpha`, read in a fork of Darkly). Breeze was not checked, UNVERIFIED.
2. When colors are applied, the inactive `[Colors:Header]` is filled from `[Colors:Window]` unless the accent color tints the header (plasma-workspace 6 `kcms/colors/colorsapplicator.cpp`). An inactive title bar therefore gets the see-through window color.
3. Applications that draw their own background, such as most GTK and Electron applications, stay opaque.

---

### Application style and window decoration forks

1. Rename everything in the fork, not only the file names: plugin file names and ids, the style key, the config file (for example `glassrc`), D-Bus names, translation domains and the C++ namespace. The decoration settings page loads every `org.kde.kdecoration3` plugin into one process to list them (KWin 6 `src/kcms/decoration/decorationmodel.cpp`). Two copies with the same symbols in one process can collide, inferred. A full rename lets the original stay installed with its own settings.
2. A decoration plugin without themes is listed with its theme name equal to its `Name` (`decorationmodel.cpp`), so a Global Theme selects it with `library=<plugin id>` and `theme=<Name>`.
3. Change defaults in the `.kcfg` files and also in any fallback written in the code, and update the upstream unit tests that check those defaults.
4. Keep the upstream license headers and authors, and list every change in a CHANGES file.

---

### Sources

| Source | Version | Used for |
|---|---|---|
| https://invent.kde.org/plasma/libplasma | Plasma 6 | selectors, `plasmarc` keys and defaults, element use, missing widget placeholder |
| https://invent.kde.org/frameworks/ksvg | KDE Frameworks 6 | selector file lookup |
| https://invent.kde.org/plasma/plasma-workspace | Plasma 6 | desktop widget blur, Global Theme apply, layout reset, color applier |
| https://invent.kde.org/plasma/kwin | Plasma 6, and the contrast effect removal through the GitLab API | blur capability, blur color matrix, contrast effect removal, decoration page |
| https://invent.kde.org/frameworks/kpackage | KDE Frameworks 6 | package listing by `KPackageStructure` |
| https://invent.kde.org/documentation/develop-kde-org, `content/docs/plasma/theme/` | master | folder meanings, `plasmarc` |
