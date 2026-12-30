# Widget Release

Contents:

- [Tests](#tests)
- [Making the .plasmoid file](#making-the-plasmoid-file)
- [Installing and upgrading](#installing-and-upgrading)
- [Installing by KDE Store id](#installing-by-kde-store-id)
- [Publishing on store.kde.org](#publishing-on-storekdeorg)
- [Sources](#sources)

How to test a Plasma 6 widget, make the `.plasmoid` file, install and upgrade it, install one by KDE Store id, and publish it on store.kde.org. The rules live in [SKILL.md](../../SKILL.md). The project layout is in [widget-basics.md](widget-basics.md), finding an installed id in [widget-plugin-ids.md](../desktop/widget-plugin-ids.md).

Checked against the Plasma 6 sources and the KDE Frameworks 6 sources listed at the end, and the develop.kde.org widget pages. Commands that were not executed are marked UNVERIFIED.

---

### Tests

Run every test in an isolated container. Copy the package and the tests into the image with `COPY`, never mount a host folder, and use a throwaway `HOME` and `XDG_*` folders, fake keys in a throwaway keyring and invented fixture data. Pin the base image by digest, and on Arch pin the Plasma version with an Arch Linux Archive date.

1. Unit tests: the `.mjs` modules with the Node test runner. The Node.js manual: "The Node.js test runner can be invoked from the command line by passing the `--test` flag".

```bash
node --test 'tests/unit/**/*.test.mjs'
```

2. QML tests: Qt Quick Test `TestCase` files from `import QtTest`, run by `qmltestrunner` from qt6-declarative, with `QT_QPA_PLATFORM=offscreen` and inside `dbus-run-session` when the widget talks to D-Bus.

```bash
/usr/lib/qt6/bin/qmltestrunner -input tests/qml
```

3. Lint every view:

```bash
/usr/lib/qt6/bin/qmllint -I /usr/lib/qt6/qml package/contents/ui/main.qml
```

4. Smoke test the installed package inside the container: `kpackagetool6 -t Plasma/Applet -i package` into the throwaway home, then `plasmawindowed org.example.weather`, and check that it starts with no QML error.

Run the container with no network and no privileges, then copy the results out with `docker cp`:

```bash
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 weather-widget-test:qml
```

UNVERIFIED as written, the pattern runs in a real widget's suite. On the desktop itself, `plasmawindowed <id>` and `plasmoidviewer -a package` (from plasma-sdk) show a widget in its own window, per the develop.kde.org Testing page.

---

### Making the .plasmoid file

A `.plasmoid` file is a zip archive of the package. Measured here with KPackage 6: an archive with `metadata.json` and `contents/` at the top level installs, and so does one whose only top-level entry is a folder holding them, because KPackage steps into a single top folder (`src/kpackage/private/packagejobthread.cpp`). It also accepts tar archives. Put `metadata.json` at the top level, as the release archive of a published widget does. From inside `package/`:

```bash
zip -r ../org.example.weather-1.0.0.plasmoid metadata.json contents
```

```bash
unzip -l ../org.example.weather-1.0.0.plasmoid
```

Leave tests, screenshots, `.git` and build scripts out of the archive.

---

### Installing and upgrading

All three were measured here in a throwaway `XDG_DATA_HOME` with kpackagetool6 from KPackage 6:

```bash
kpackagetool6 -t Plasma/Applet -i org.example.weather-1.0.0.plasmoid
```

```bash
kpackagetool6 -t Plasma/Applet -u org.example.weather-1.0.0.plasmoid
```

```bash
kpackagetool6 -t Plasma/Applet -r org.example.weather
```

1. `-i` on an installed id fails with `already exists` and exit 4.
2. `-u` (`--upgrade`) removes the installed copy and installs the new one (`src/kpackagetool/kpackagetool.cpp`). It worked with an unchanged `Version`, and it exits 2 with `Plugin ... is not installed` when there is nothing to upgrade.
3. Both take a `.plasmoid` file or the `package/` folder. Never use `--global`.

Then restart plasmashell so it loads the new QML. A running plasmashell keeps the old QML, an observation from a real widget, UNVERIFIED in source:

```bash
systemctl --user restart plasma-plasmashell
```

---

### Installing by KDE Store id

`/usr/lib/kf6/kpackagehandlers/knshandler` comes from frameworkintegration. It takes one `kns://<knsrc file>/<provider>/<entry id>` address. The widget knsrc file is `plasmoids.knsrc` (plasma-workspace 6, `KPackageStructure=Plasma/Applet`), and the provider id of the KDE Store is `api.kde-look.org`, from https://autoconfig.kde.org/ocs/providers.xml, the KNewStuff default provider list (`src/core/enginebase.cpp`).

```bash
/usr/lib/kf6/kpackagehandlers/knshandler kns://plasmoids.knsrc/api.kde-look.org/<id>
```

UNVERIFIED, not run here because it installs into the real home. Read in frameworkintegration 6 `src/kpackage-install-handlers/kns/main.cpp`:

1. The knsrc file is found by the host part of the address, and the path must be exactly provider and id.
2. It installs only an entry the store reports as downloadable, and prints `already installed.` for every other state. So it does not upgrade an installed widget. Use `kpackagetool6 -u` with the new file, or Get New Widgets.
3. Every run also creates `~/.local/share/knewstuff3/window-decorations.knsregistry` and the link `aurorae.knsregistry` when they are missing.

---

### Publishing on store.kde.org

1. Log in and open https://store.kde.org/product/add, which sends a visitor who is not logged in to the login page (measured: HTTP 302 to `/oauth/login`).
2. Category: Plasma 6 Extensions, then Plasma 6 Applets. The API names that category `Plasma 6 Applets`, type id 706, and `plasmoids.knsrc` lists `Categories=Plasma 6 Extensions`, which is how Get New Widgets finds it.
3. Form fields, from one owner's listing record and UNVERIFIED here, because the form needs a login: product name, the same as `Name` in `metadata.json`, whether it is original work, license, the same SPDX id as `metadata.json`, version, a source link, the logo, tags, description and changelog.
4. Logo: a square PNG, for example 512 by 512 pixels rendered from an SVG. The API lists the logo as the first preview picture, before the gallery (measured).
5. Gallery: screenshots rendered in an isolated container from the widget code, with invented accounts, names and numbers only. Never a screenshot of a real desktop, which shows names, e-mail addresses, notifications and keys.
6. Files tab: upload the `.plasmoid` file. Afterwards the API shows its file name, `download_version1` and `downloadtags1` `data##mimetype=application/zip` (measured on two live widgets).
7. The Files tab has a "Download lock for archived files" box. Its effect is not documented anywhere found. Leave it at its default and do not rely on it. UNVERIFIED.

Check the product through the OCS API, which Get New Widgets and knshandler read:

```bash
curl -s "https://api.kde-look.org/ocs/v1/content/data/<id>" | grep -o '<statuscode>[0-9]*</statuscode>'
```

`https://api.kde-look.org/ocs/v1/content/data/<id>` answers `statuscode` 999 with `unknown request` for an id that does not exist yet and for a wrong id (measured with id 999999999), so 999 alone cannot tell them apart. Check the id on the product page, `https://store.kde.org/p/<id>`, and wait for `statuscode` 100 before testing an install from the store.

---

### Sources

| Source | Version | Used for |
|---|---|---|
| https://invent.kde.org/documentation/develop-kde-org, `content/docs/plasma/widget/` (setup, configuration, porting_kf6, testing, properties) | master | metadata keys, PlasmoidItem, config pages, testing tools |
| https://invent.kde.org/frameworks/kpackage | KDE Frameworks 6 | archive install, id pattern, `--upgrade` |
| https://invent.kde.org/frameworks/frameworkintegration | KDE Frameworks 6 | knshandler |
| https://invent.kde.org/frameworks/knewstuff | KDE Frameworks 6 | default provider, `kns://` address form |
| https://invent.kde.org/plasma/plasma-workspace | Plasma 6 | layout reset, QML D-Bus module, `plasmoids.knsrc` |
| https://doc.qt.io/qt-6/qtqml-javascript-imports.html | Qt 6 | `.mjs` modules |
| https://nodejs.org/api/test.html | Node.js 26 | `node --test` |
| https://api.kde-look.org/ocs/v1/content/data/ | live | store API answers |
