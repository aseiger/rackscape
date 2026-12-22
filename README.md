# rackscape

Draw the **faces of your rack** — switch front panels, bridge members, compute-tray gadgets —
from plain **JSON specs**, into clean SVG (and PNG with headless Chrome). Every port in its real
physical place, wired by lines to labelled device blocks.

The renderer is deliberately *dumb*: it knows geometry and layout, nothing about
SNMP, switches or your network. A separate builder script of yours turns real
evidence into a spec; the renderer turns any spec into a picture. Same JSON in →
byte-identical SVG out, so diagrams are diffable artifacts.

```
python3 -m rackscape examples/tor48.json --png
```

![full-featured demo](docs/img/full-featured.png)

*A generic 24×GE PoE + 4×SFP switch spec exercising every annotation: link-state colors, PoE dots with
watts, untagged/trunked VLAN labels, gold core uplink, no-MAC block, multi-device
ports, evidence tags, custom legend chips.*

**🖼 Live gallery: 30+ real-world switch layouts at [aseiger.github.io/rackscape](https://aseiger.github.io/rackscape/)** — specs under `examples/homelab/`.

## What it draws

* **RJ45 banks** — any count, arranged as a single row or an *n×m grid* (`cols`),
  with per-row cable direction (`side` / `sides`) so upper rows fan up and lower
  rows fan down. PoE dots with watts on the connector lines.
* **Cage arrays** — `sfp`, `sfp+`, `qsfp`, `qsfp28`, `qsfp-dd`, `osfp` (real relative
  sizes), as a horizontal row, a vertical column (`orient: col`), or any
  rows×cols grid; `vcenter` centres them on the panel.
* **LCDs** with text lines, and **generic labelled blocks** (console, USB, BMC, PSU…).
* **Virtual panels** — logical port boxes for VM bridges / container hosts.
* **Device blocks** connected to every port: auto-sized, collision-pushed while
  preserving port order, band-centred under their ports; upper bands share a bottom
  edge and lower bands a top edge so connector lines never cross a neighbour box.
* **Trunk tokens** — a port carrying many VLANs shows a short token (`T1`) and the panel's
  `trunks` map spells every one out in a color-coded footer: `{"T1": "v10 +v20 +v30"}`.
  Nothing gets truncated; dense panels stay readable.

* **Label auto-fit** — VLAN text shrinks to fit its port (and keeps clear of the PoE
  badge); if even that is impossible it ellipsizes rather than spilling into a neighbour.

* **Connector slope cap** — lines never lean more than `panel.max_angle` degrees off
  vertical (default **80**); bands are automatically pushed farther from the chassis so
  that holds. Lower it (e.g. 45) for straighter, taller layouts; raise it toward 80 to
  pack things tighter. See the trade-off at three settings (same panel):

  ![max_angle comparison](docs/angle-comparison.png)

* The whole panel is **uniformly scaled** (ports keep aspect ratio) until it spans
  ~60 % of its widest device band, so connector lines come out near-vertical
  (`panel.scale_to` tunes it).

## Generating specs

Hand-writing specs works for one-offs; for real networks see
[`generator/`](generator/README.md) — an evidence collector (SNMPv2c + web-firmware
drivers) that audits switches and emits validated rackscape specs. It gates every
output through `python3 -m rackscape --check`.

## Spec format (one JSON per panel)

```jsonc
{
  "name": "tor48",                      // output: face-<name>.svg
  "title": "Generic 48×GE + QSFP-DD column",
  "captured": "2026-01-01",             // optional stamp; or set "stamp" verbatim
  "legend_vlans": {"1": "LAN"},         // optional colour chips row
  "vlan_colors":  {"1": "#4a7ebb"},
  "legend_extra": [["#f3f7f3", "#7aa87a", "custom chip"]],   // extra legend swatches

  "panel": {
    "uplink": "qd1",                    // pid drawn gold
    "segments": [                       // left -> right, as on the real front panel
      {"kind": "lcd",   "lines": ["OS-48", "PoE 740W"], "h": 82},
      {"kind": "gap",   "px": 16},
      {"kind": "rj45",  "id": "bank", "n": 24, "start": 1, "cols": 24,
       "idfmt": "ge{}", "top": 12, "side": "up", "poe": true},
      {"kind": "rj45",  "align_left": "bank", "n": 24, "start": 25, "cols": 24,
       "idfmt": "ge{}", "top": 60, "side": "down"},
      {"kind": "gap",   "px": 30},
      {"kind": "cage",  "type": "qsfp-dd", "orient": "col", "n": 2,
       "idfmt": "qd{}", "vcenter": true, "side": "down"},
      {"kind": "block", "w": 34, "h": 30, "label": "console"}
    ]
    // or:  {"kind": "virtual", "ports": [ {name, lab, w, gap, color, block_kind, lines, tag} ]}
  },

  "ports": {                            // keyed by the id the idfmt produces
    "ge1": {"up": true, "learned": true, "poe_on": true, "watts": 6.4,
            "vlan_label": "v10 +v99", "vlan_color": "#2aa198",
            "block": {"kind": "dev",     // dev | core | nomac
                      "tag": "[src]",
                      "lines": [["host-a", "10.0.0.7"], ["host-b", "10.0.0.8"]]}}
  }
}
```

Segment vocabulary: `rj45`, `cage`, `lcd`, `block`, `gap`.
`idfmt` is a `str.format` pattern — use it to map panel positions onto whatever
interface names your evidence uses. `id` + `align_left` stack a second bank under a
previous one. Ports with no `block` draw without a device box; ports absent from
`ports` render as "down".

## Layout rules the engine guarantees (and tests assert)

* deterministic output — same spec, identical bytes
* well-formed SVG, positive canvas
* nothing drawn outside the canvas, whatever the band widths
* block widths clamped to 380 px; panel scale clamped to 0.6–3.2
* every segment of `n` ports yields exactly `n` connector anchors

## Validation & error handling

`render()` validates the spec first and raises `SpecError` listing **every** problem
at once, each with a path into the document and did-you-mean hints:

```
$ python3 -m rackscape --check /tmp/bad.json
/tmp/bad.json: 3 problem(s)
  - panel.segments[0].cols: must be an integer >= 1, got 0
  - panel.segments[1].type: unknown cage type 'qsfp+'; did you mean 'sfp+'?
  - panel.segments[1]: port id '1' already defined by panel.segments[0]
```

`python3 -m rackscape --check <files>` validates without rendering (exit 1 on any
problem). Malformed JSON is reported with line/column. `validate(spec)` is also
importable and returns the error list directly. Optional keys (`title`, `captured`,
`legend_vlans`, per-port state) may be omitted; unknown-but-harmless values are
rejected rather than silently ignored.

## Tests

```
python3 -m unittest discover -s tests -v
```

The suite sweeps port counts (1–52), grid shapes, all cage types × orientations ×
grids, every up/learned/PoE combination, missing/unknown fields, extreme long
names, and renders every bundled example. Pure standard library; no network.

## Requirements

Python ≥ 3.8, nothing else. PNG rasterisation additionally uses headless Chrome
or Chromium (`--png`).

## Status / ideas

v0.1 — engine + examples + tests extracted from a home-network audit pipeline.
Planned: spec schema validation with helpful errors, rack elevations, VLAN-coloured
connector lines, interactive HTML mode.
