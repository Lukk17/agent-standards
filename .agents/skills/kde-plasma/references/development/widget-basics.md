# Widget Basics

Contents:

- [Project layout](#project-layout)
- [metadata.json](#metadatajson)
- [QML entry point](#qml-entry-point)
- [Configuration](#configuration)
- [Sources](#sources)

How to start a Plasma 6 widget (plasmoid): the project layout, `metadata.json`, the QML entry point and the configuration pages. The rules live in [SKILL.md](../../SKILL.md). Data, secrets and local commands are in [widget-data.md](widget-data.md), testing, packaging and publishing in [widget-release.md](widget-release.md). Placing an installed widget on a panel is in [panels-and-widgets.md](../desktop/panels-and-widgets.md), finding its id in [widget-plugin-ids.md](../desktop/widget-plugin-ids.md).

Checked against the Plasma 6 sources and the KDE Frameworks 6 sources listed at the end, and the develop.kde.org widget pages. Commands that were not executed are marked UNVERIFIED.

---

### Project layout

Only `package/` is installed and shipped. Tests, store pictures and build scripts stay outside it, as the develop.kde.org Setup page describes.

```text
weather-widget/
  package/
    metadata.json
    contents/
      ui/main.qml
      ui/CompactView.qml
      ui/FullView.qml
      ui/ConfigGeneral.qml
      config/main.xml
      config/config.qml
      code/forecast.mjs
  tests/
    unit/forecast.test.mjs
    qml/tst_widget.qml
    docker/qml.Dockerfile
  docs/store-assets/
```

---

### metadata.json

```json
{
    "KPackageStructure": "Plasma/Applet",
    "KPlugin": {
        "Authors": [{ "Name": "Example Author" }],
        "Category": "System Information",
        "Description": "Shows the weather for one city",
        "Icon": "weather-clear",
        "Id": "org.example.weather",
        "License": "GPL-3.0-or-later",
        "Name": "Weather Example",
        "Version": "1.0.0",
        "Website": "https://example.org/weather-widget"
    },
    "X-Plasma-API-Minimum-Version": "6.0"
}
```

| Key | Rule |
|---|---|
| `KPackageStructure` | `Plasma/Applet`, which makes the folder a widget package |
| `Id` | The install folder name under `~/.local/share/plasma/plasmoids/` and the id panels store. KPackage accepts only letters, digits, `_`, `-` and `.` (`^[\w\-\.]+$` in `packagejobthread.cpp`). Never change it after a release |
| `Version` | Raise it on every release and use the same value in the store form |
| `X-Plasma-API-Minimum-Version` | The Setup page: "is required to enable Plasma 6 support. Plasmoids without this key are assumed to only work with Plasma 5 and will not be made available in the UI." Set it to the oldest Plasma version you tested |
| `License` | An SPDX id, the same as the `LICENSE` file and the store form |
| `Category` | One of the names on the develop.kde.org Widget Properties page |

Ship `metadata.json` only. The Setup page calls a `metadata.desktop` file discouraged.

---

### QML entry point

The root item is a `PlasmoidItem`. The KF6 porting guide: "The root QML object of a plasmoid is now required to be a `PlasmoidItem`". The representations, the tooltip and `expanded` are properties of that root item. The attached `Plasmoid` object is the applet: `Plasmoid.configuration`, `Plasmoid.formFactor`, `Plasmoid.location`, `Plasmoid.title`, `Plasmoid.icon`, `Plasmoid.backgroundHints`.

```qml
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents

import "../code/forecast.mjs" as Forecast

PlasmoidItem {
    id: root

    readonly property bool onDesktop: Plasmoid.formFactor === PlasmaCore.Types.Planar

    preferredRepresentation: onDesktop ? fullRepresentation : compactRepresentation
    toolTipMainText: Plasmoid.title

    compactRepresentation: Kirigami.Icon {
        source: Plasmoid.icon
        MouseArea {
            anchors.fill: parent
            onClicked: root.expanded = !root.expanded
        }
    }

    fullRepresentation: ColumnLayout {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 16
        PlasmaComponents.Label {
            text: Forecast.title(Plasmoid.configuration.city)
        }
    }
}
```

| Import | Holds |
|---|---|
| `org.kde.plasma.plasmoid` | `PlasmoidItem` and the `Plasmoid` attached object |
| `org.kde.plasma.core as PlasmaCore` | `PlasmaCore.Types` (form factors, locations, background hints) |
| `org.kde.plasma.components as PlasmaComponents` | Plasma controls (Label, Button, Menu) |
| `org.kde.kirigami as Kirigami` | `Kirigami.Units`, `Kirigami.Icon`, `Kirigami.Heading`, which replace the Plasma 5 `PlasmaCore.Units` and `PlasmaCore.IconItem` |
| `org.kde.ksvg as KSvg` | SVG theme pieces, which moved out of Plasma Framework |
| `org.kde.plasma.plasma5support as Plasma5Support` | `DataSource`, the old data engines |
| `org.kde.kcmutils as KCM` | Root types of configuration pages |

Keep the logic in plain `.mjs` modules under `contents/code/` with no Qt import, so `node --test` runs them without Qt. Qt calls `.mjs` files ECMAScript modules and imports them from QML as shown above. The QML files then only connect data to controls.

---

### Configuration

`contents/config/main.xml` is the schema. The develop.kde.org Configuration page: the properties "will be serialized into `~/.config/plasma-org.kde.plasma.desktop-appletsrc`. All properties will be accessible with `plasmoid.configuration.variableName` regardless of what group it's in."

```xml
<?xml version="1.0" encoding="UTF-8"?>
<kcfg xmlns="http://www.kde.org/standards/kcfg/1.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.kde.org/standards/kcfg/1.0 http://www.kde.org/standards/kcfg/1.0/kcfg.xsd">
  <kcfgfile name=""/>
  <group name="General">
    <entry name="city" type="String">
      <default>Paris</default>
    </entry>
    <entry name="refreshMinutes" type="Int">
      <default>30</default>
      <min>5</min>
      <max>240</max>
    </entry>
  </group>
</kcfg>
```

`contents/config/config.qml` lists the tabs of the configure dialog:

```qml
import QtQuick
import org.kde.plasma.configuration

ConfigModel {
    ConfigCategory {
        name: i18n("General")
        icon: "configure"
        source: "ConfigGeneral.qml"
    }
}
```

The porting guide: the root of a configuration page "now must be one of the KCM components from the `org.kde.kcmutils` import", most often `KCM.SimpleKCM`. Each key gets a `cfg_<name>` property bound to a control, and Apply writes it:

```qml
import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM

KCM.SimpleKCM {
    property alias cfg_city: cityField.text

    Kirigami.FormLayout {
        QQC2.TextField {
            id: cityField
            Kirigami.FormData.label: i18n("City:")
        }
    }
}
```

---

### Sources

| Source | Version | Used for |
|---|---|---|
| https://invent.kde.org/documentation/develop-kde-org, `content/docs/plasma/widget/` (setup, configuration, porting_kf6, testing, properties) | master | metadata keys, PlasmoidItem, config pages, testing tools |
| https://invent.kde.org/frameworks/kpackage | KDE Frameworks 6 | archive install, id pattern, `--upgrade` |
| https://doc.qt.io/qt-6/qtqml-javascript-imports.html | Qt 6 | `.mjs` modules |
| https://nodejs.org/api/test.html | Node.js 26 | `node --test` |
