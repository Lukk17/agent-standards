# Device Names and Order

Contents:

- [HDMI and DisplayPort sound outputs](#hdmi-and-displayport-sound-outputs)
- [Which monitor is behind a device number](#which-monitor-is-behind-a-device-number)
- [Renaming cards, outputs and inputs](#renaming-cards-outputs-and-inputs)
- [Device order in the Plasma volume applet](#device-order-in-the-plasma-volume-applet)
- [The hold script](#the-hold-script)

Read this when HDMI sound outputs carry the wrong monitor name, when a device number moved after a cable change, to give cards and their outputs and inputs clear names, or to set the order the desktop volume applet lists them in. The rules live in [SKILL.md](../../SKILL.md). The general audio stack is in [pipewire-wireplumber.md](pipewire-wireplumber.md).

Everything here ran on one host with PipeWire 1, WirePlumber 0.5 and Plasma 6. Commands that were not executed are marked UNVERIFIED.

---

### HDMI and DisplayPort sound outputs

A graphics card's sound function has one ALSA device per possible monitor output. With the default profile PipeWire shows one HDMI sink. With the Pro Audio profile it shows one sink per ALSA device, named `alsa_output.<card>.pro-output-<N>`, where `<N>` is the ALSA device number. Pick the profile in the volume applet or with `pactl set-card-profile <card> pro-audio`.

The driver hands out those device numbers per connected monitor. They are not tied to a socket on the card. Measured on one host: after two cable moves on other sockets, a monitor whose cable never moved went from device 3 to 7 and back to 3. So any name keyed on `pro-output-<N>` can point at the wrong monitor after a cable change, a new monitor, or a monitor that was off at boot.

---

### Which monitor is behind a device number

Read it from the monitor itself, never from the socket label. The ELD control of each device holds the data the monitor sent, and bytes 21 onward hold its name, as many bytes as the low five bits of byte 5 say. Read-only:

```bash
for d in <device numbers>; do printf "%s: " "$d"; amixer -c <card> cget iface=PCM,name=ELD,device="$d" | sed -n 's/.*: values=//p' | tr ',' '\n' | gawk 'NR==5{n=and(strtonum($0),31)} NR>20 && NR<=20+n{printf "%c", strtonum($0)} END{print ""}'; done
```

`ls /proc/asound/card<N>/` lists the devices as `pcm<N>p`. An empty name means no monitor is connected to that device now. Run it again after every cable move and compare with the names in the renaming file below.

---

### Renaming cards, outputs and inputs

WirePlumber 0.5 renames in one section, `monitor.alsa.rules`, in a drop-in such as `~/.config/wireplumber/wireplumber.conf.d/53-device-names.conf`. A card is matched by `device.name`, an output or input by `node.name`, as `/usr/share/doc/wireplumber/examples/wireplumber.conf.d/alsa.conf` shows. Read the names with `pactl list short sinks`, `pactl list short sources` and `pactl list cards short`.

```text
monitor.alsa.rules = [
  {
    matches = [ { device.name = "<alsa_card.name>" } ]
    actions = { update-props = { device.description = "<Brand> <what it is> <model>" } }
  }
  {
    matches = [ { node.name = "<alsa_output.card.pro-output-N>" } ]
    actions = {
      update-props = {
        node.description = "<Brand> monitor speakers <model>"
        node.nick = "<Brand> monitor speakers <model>"
      }
    }
  }
]
```

1. Name a device by brand, then what it is, then the model, so the owner recognises it at once.
2. Set both `node.description` and `node.nick`. Applets show one or the other.
3. Back up the drop-in before each change, restart with `systemctl --user restart wireplumber` (it interrupts sound, ask first), then check every name with `pactl list sinks`, `pactl list sources` and `pactl list cards`, and that the default sink and source did not change.
4. Rename only. Never disable or hide a device for a naming request.

Older WirePlumber 0.4 used Lua files for this, so a forum snippet in Lua is wrong for 0.5.

---

### Device order in the Plasma volume applet

The volume applet (plasma-pa) no longer sorts devices. Its merged merge request 259, "stop sorting devices by their defaultness", says "a persistent stable order is much more useful than always having the default device at the top" (https://invent.kde.org/plasma/plasma-pa/-/merge_requests/259). The list then follows the order PipeWire created the devices in, inferred from that change and from the measurement below, high confidence. So a graphics card with four HDMI outputs can list all four before the headset the owner uses daily.

No setting in Plasma or WirePlumber changes that order. A WirePlumber script can: it holds back the profile selection of each card until the cards listed before it have created their outputs and inputs, so the nodes appear in the chosen order.

Tested after a WirePlumber restart, on WirePlumber 0.5 and PipeWire 1.6: outputs and inputs came out in the listed order, the default sink and source stayed, and the journal showed no error. The order after a reboot is UNVERIFIED until a reboot test.

Limit: a device that is created again while the session runs, such as a USB headset plugged back in, goes to the end of the list until the next login or WirePlumber restart.

---

### The hold script

Two files. The script, `~/.local/share/wireplumber/scripts/custom/device-order.lua`:

```lua
log = Log.open_topic ("s-device-order")

local args = ...
args = args and args:parse () or {}

order = args["device.order"] or {}
hold_timeout_msec = tonumber (args["hold.timeout-msec"]) or 3000

stage_of = {}
for i, name in ipairs (order) do
  stage_of[name] = i
end

stage_done = {}
held = {}
timer = nil

function firstStageNotDone ()
  for i = 1, #order do
    if not stage_done[i] then
      return i
    end
  end
  return #order + 1
end

function stopTimer ()
  if timer then
    timer:destroy ()
    timer = nil
  end
end

function releaseHeld ()
  local source = Plugin.find ("standard-event-source")
  if not source then
    log:warning ("standard-event-source not found, cannot release devices")
    return
  end
  local devices_om = source:call ("get-object-manager", "device")
  local limit = firstStageNotDone ()

  local ready = {}
  for id, stage in pairs (held) do
    if stage <= limit then
      table.insert (ready, { id = id, stage = stage })
    end
  end
  table.sort (ready, function (a, b) return a.stage < b.stage end)

  for _, h in ipairs (ready) do
    held[h.id] = nil
    local device = devices_om:lookup {
      Constraint { "bound-id", "=", h.id, type = "gobject" }
    }
    if device then
      log:info (device, "releasing profile selection of " ..
          tostring (device.properties["device.name"]))
      source:call ("push-event", "select-profile", device, nil)
    end
  end

  if next (held) == nil then
    stopTimer ()
  end
end

function armTimer ()
  if timer then
    return
  end
  timer = Core.timeout_add (hold_timeout_msec, function ()
    timer = nil
    local stage = firstStageNotDone ()
    if stage <= #order then
      log:notice ("device " .. order[stage] .. " created no nodes within " ..
          tostring (hold_timeout_msec) .. " ms, not waiting for it")
      stage_done[stage] = true
    end
    releaseHeld ()
    if next (held) ~= nil then
      armTimer ()
    end
    return false
  end)
end

SimpleEventHook {
  name = "custom/device-order-hold-profile",
  after = { "device/find-stored-profile", "device/find-preferred-profile",
            "device/find-best-profile" },
  before = "device/apply-profile",
  interests = {
    EventInterest {
      Constraint { "event.type", "=", "select-profile" },
    },
  },
  execute = function (event)
    local device = event:get_subject ()
    local name = device.properties["device.name"]
    local stage = name and stage_of[name]
    if not stage or firstStageNotDone () >= stage then
      return
    end

    held[device["bound-id"]] = stage
    log:info (device, "holding profile selection of " .. name ..
        " until the devices listed before it have nodes")
    event:stop_processing ()
    armTimer ()
  end
}:register ()

SimpleEventHook {
  name = "custom/device-order-node-added",
  interests = {
    EventInterest {
      Constraint { "event.type", "=", "node-added" },
      Constraint { "device.id", "+", type = "pw" },
    },
  },
  execute = function (event)
    if firstStageNotDone () > #order then
      return
    end

    local node = event:get_subject ()
    local source = event:get_source ()
    local devices_om = source:call ("get-object-manager", "device")
    local device = devices_om:lookup {
      Constraint { "bound-id", "=", node.properties["device.id"], type = "gobject" }
    }
    if not device then
      return
    end

    local name = device.properties["device.name"]
    local stage = name and stage_of[name]
    if not stage or stage_done[stage] then
      return
    end

    stage_done[stage] = true
    log:info (device, "device " .. name .. " has nodes, stage " ..
        tostring (stage) .. " done")
    Core.sync (function ()
      releaseHeld ()
    end)
  end
}:register ()
```

The configuration, `~/.config/wireplumber/wireplumber.conf.d/54-device-order.conf`, lists the cards by `device.name` in the order wanted. List every card that has outputs or inputs, a webcam included, so the inputs are ordered too:

```text
wireplumber.components = [
  {
    name = custom/device-order.lua, type = script/lua
    provides = hooks.device.profile.custom-order
    arguments = {
      device.order = [
        "<first card, for example the daily headset>"
        "<second card>"
        "<third card>"
        "<webcam card>"
      ]
      hold.timeout-msec = 3000
    }
  }
]

wireplumber.components.rules = [
  {
    matches = [ { provides = "policy.device.profile" } ]
    actions = { merge = { wants = [ hooks.device.profile.custom-order ] } }
  }
]
```

1. Check the syntax before the restart: `luac -p <script>` and `spa-json-dump <conf>`.
2. A card that never creates a node, for example one that is unplugged, holds the cards after it for at most `hold.timeout-msec` each, and the journal then says "created no nodes within".
3. Check after `systemctl --user restart wireplumber`: `pactl list short sinks` and `pactl list short sources` show the new order, the default sink and source are unchanged, every custom name still shows, and `journalctl --user -u wireplumber -b` has no new error.
4. Undo: remove both files and restart WirePlumber.
