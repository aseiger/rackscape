# generator — scan your network, emit rackscape specs

The *evidence* half of the rackscape split: `rsgen` audits switches and hosts
(SNMPv2c, cheap web-UI firmware, or your own scripts) and emits faceplate
**spec JSON** that the rackscape renderer draws. The renderer stays dumb —
geometry only; everything protocol-shaped lives here.

```
inventory.json          what exists: devices, how to reach them, panel layouts, VLANs
    |  rsgen collect    SNMP walks + web scrapes -> raw dumps + normalized evidence
    v                   (raw/<dev>.evidence.json)
    |  rsgen build      pure, offline, deterministic — evidence -> specs/<dev>.json
    v
    |  rsgen check      every spec through the rackscape validator
    v
    python3 -m rackscape specs/tor1.json --png
```

Same evidence in → byte-identical spec out; `rsgen manifest` writes
`raw.sha256` so re-audits are diff-verifiable.

## Which driver for *my* hardware?

| what you have | use | notes |
|---|---|---|
| Any managed switch with SNMP: UniFi USW*, MikroTik CRS, Cisco SG/Catalyst, Aruba, Netgear Plus, Zyxel, TP-Link Omada, pfSense/OPNsense… | `snmp` | enable a **read-only v2c community** on the device (cheat sheet below). Port↔device mapping comes from Q-BRIDGE-MIB — works on anything that exposes it |
| ArubaOS S1500/S2500/S3500 (ProCurve-era) | `snmp` + `"private_mibs": "aruba-mas"` | adds PoE watts **and** per-port PVID, which this firmware hides from standard MIBs |
| Cisco-style switches exposing POWER-ETHERNET-MIB | `snmp` + `"poe_mibs": "power-ethernet"` | PoE on/off per port (AT-MIB has no measured watts — dot without a number) |
| Cheap "web-managed" switch with **no SNMP** (RealHD, MokerLink, VIGILINK, some TP-Link/TL-SG, many AliExpress 8-port PoE) | `web` | the UI is HTML tables behind cookie auth. Try `"style": "md5-cat"` first; if every page bounces to login, try `"b64-colon"`. The pages (`fwd_page`, `stats_page`, `poe_page`, `pvid_page`) are configurable — see module docstring |
| A controller with a JSON API (Omada, campus controllers…) | `api` | generic endpoint + field map; bring your own paths. Plumbing is tested; no real vendor platform has been audited with it yet |
| VM bridges, firewalls, anything scriptable (Proxmox `vmbr0`, an OpenWrt box) | `python` | a small builder returns the spec dict — see `builders/virtual_bridge.py` |
| A switch that answers **nothing**, or you just want the panel art | any inventory, no collect | segments alone give you a layout-only faceplate; skip `collect`, `build` uses empty state |

If two drivers both work, prefer `snmp` (deterministic MIBs beat HTML scraping).
Mixed estates are normal in one `inventory.json` — each device picks its own driver.

## Enabling read-only SNMP (per-brand cheat sheet)

Give the audit host a locked-down **read-only** community; never enable RW for
this. Store it in an env var, never in the inventory file.

| brand | where to enable |
|---|---|
| UniFi (Network app) | Settings → Networks → Global Network Settings → SNMP → v2c, Read Only community. Some USW models: SSH in, `set snmp community <c>` |
| MikroTik RouterOS 7 | `/snmp set enabled=yes`; `/snmp community add name=<c> address=0.0.0.0/0 security=read-only` — restrict `address` to your audit host if you can |
| Cisco IOS / SG small business | `snmp-server community <c> ro` (plus `access-list` to scope sources) |
| ArubaOS-Switch (S2500 etc.) | `snmp-server community "<c>"` in config mode; older firmware may only accept it over the CLI/HTTPS-API, not the legacy web UI |
| Netgear Plus / Managed | Web UI → Management → System → SNMP → enable v2c, read-only community |
| TP-Link smart/Omada switches | Web UI usually under `Application → SNMP` or `Status → SNMP`; enable v2c read-only |
| Zyxel | Configuration → Monitoring → SNMP → SNMPv2c read-only |
| pfSense | System → Package Manager → install `pfSense-pkg-SNMP-Service` (net-snmp), set community, restrict source subnet |
| OPNsense | Services → SNMP → Enable, read-only community, limit access networks |

Verify before wiring it into the inventory:
`python3 -m rsgen collect <devname>` and check `raw/<devname>.evidence.json`
has nonzero `ports` — or with any SNMP tool: `snmpwalk -v2c -c <community> <ip> 1.3.6.1.2.1.2.2.1.2`.

## Getting your panel geometry (the `segments` array)

The renderer needs to know what your switch's front face looks like — port
blocks, rows, cages — because no protocol reports that.

1. **Browse the gallery**: <https://aseiger.github.io/rackscape/> — 39 popular
   home-lab and enterprise panels drawn layout-only.
2. **Yours is there?** Copy its `panel.segments` from
   [`../examples/homelab/`](../examples/homelab/) into your device entry
   (e.g. `usw-pro-24-poE.json`). Keep the `idfmt`s consistent with your
   `uplink` value; rename them freely (`ge{}`, `eth{}`…) as long as the ports
   dict and uplink agree.
3. **Not there?** Describe the face left→right as segments — RJ45 banks
   (`n`, optional `cols` for grids, `sides` per row), `gap`, then cages
   (`type: sfp/sfp+/qsfp28/qsfp-dd/osfp`). Iterate with
   `python3 -m rsgen check` (it lists every problem at once, with
   did-you-mean hints) and render a proof PNG. PRs adding models are very
   welcome — the gallery grows from them.

Do **not** hand-tune vertical spacing: for two-row banks use
`top: 12` + `sides: ["up","down"]`; the engine guarantees row clearance and
gap-sized pitch for 3+-row grids itself.

## End-to-end example

```bash
cd generator
cp inventory.example.json inventory.json    # then edit: your devices, VLANs, hosts_file

# creds live in env only — no secret ever enters inventory or specs
export RSGEN_TOR_SNMP_RO='readonly-c'  RSGEN_TOR_WEB_PW='admin-pass'

python3 -m rsgen collect                    # audit every device
python3 -m rsgen collect tor1 cheap1        # …or just these two
python3 -m rsgen build                      # evidence -> specs/*.json
python3 -m rsgen check                      # validate against the engine
python3 -m rsgen manifest                   # raw.sha256 — makes re-audits diffable
python3 -m rackscape specs/tor1.json --png  # draw it

# later, after a parser or layout fix — rebuild WITHOUT re-talking to devices:
python3 -m rsgen collect --replay && python3 -m rsgen build && python3 -m rsgen check
```

`--inventory other.json`, `--raw dir`, `--out dir` override the defaults;
`rsgen -h` shows everything. Global setup, VLAN names/colors, and the hosts
file (MAC → pretty name) are all in the inventory schema below.

## Inventory schema

Everything site-specific lives in `inventory.json`: `vlan_names`,
`vlan_colors`, `hosts_file` (mac→name source: `{"hosts": [{"ip","mac","rdns",
"ha":{"name"}}...]}`), and `devices[]` with a `driver` plus per-driver fields
(`ip`, `community_env` / `auth`, `segments` — passed to rackscape verbatim —
`uplink`, `core_note`, `default_untagged`). Credentials are referenced by env
var name only; no secret enters the inventory or the specs. Validation lists
every problem at once.

## Drivers in detail

| driver | reaches | evidence |
|---|---|---|
| `snmp` | SNMPv2c devices — or **v3** (`"version": 3`, `user_env`, `auth_proto: sha\|md5`, `auth_key_env`) | ifTable (link), Q-BRIDGE-MIB FDB (MACs+VLANs per port), LLDP, ARP; `"private_mibs": "aruba-mas"` adds PoE watts + per-port PVID on ArubaOS S1500/S2500/S3500; `"poe_mibs": "power-ethernet"` adds PoE on/off + class via standard RFC 3621 AT-MIB |
| `web` | managed switches whose UI is HTML tables with cookie auth (`md5-cat`: cookie = md5(user+pass); `b64-colon`: optional login POST, then base64(user:pass); `none`) | MAC forwarding table, link state, PoE watts, per-port PVID |
| `api` | switches/controllers whose management plane is JSON over HTTP | configurable endpoint + dotted-path field map (`ports_path`, `fields`), Bearer token from env; see module docstring |
| `python` | anything scriptable — virtual panels (VM bridges, firewalls) | a builder script returns the spec dict; see `builders/virtual_bridge.py` |

### Driver status — what has actually been exercised

| path | status |
|---|---|
| `snmp` v2c + Q-BRIDGE + aruba-mas | **field-proven** — used to audit real switches end to end |
| `web` md5-cat / b64-colon | **field-proven** — same audit |
| `python` builder contract | **proven** in production use |
| `snmp` v3 authNoPriv (USM) | ⚠ **UNTESTED against hardware.** Key localization verified against the RFC 3414 A.3 vectors; message build/parse round-trip unit-tested. Has never exchanged a packet with a real agent; PRIV (encryption) is not implemented (AES is outside the stdlib) — `privRequired` agents will reject us |
| `snmp poe_mibs=power-ethernet` | ⚠ **UNTESTED against hardware.** Mapping unit-tested on a synthetic RFC 3621 table; never walked a real device. The AT-MIB has no measured consumption, so `watts` stay null (dot without number) — allocation is kept raw, its vendor units are not trusted |
| `api` | plumbing **tested against a local fixture server** (auth header, path walking, evidence mapping, replay); ⚠ **no real vendor platform audited with it yet** — endpoint/field semantics in the wild are unverified |
| `web auth style none` | unit-tested (trivial) |

Evidence quirks survive as source tags (`ev['sources']`) and port flags —
e.g. ArubaOS 7.x hides access ports of non-default VLANs from
`dot1dBasePortTable`; the linear bridge-port fill is applied and those ports
carry a `bp-offset` flag shown in their block tag, instead of pretending the
mapping was clean.

## Dense trunks become tokens

An inline `vlan_label` up to 3 VLANs / 14 chars stays text; denser ports mint
a token (`T1`) and the spec's `trunks` footer spells out the full set in
legend colors. Tokens are **global within a build** — `T1..Tn` by first
appearance of each distinct VLAN-set in (device, port-id) order — so `T1`
means the same set on every faceplate of one run. Stable while the evidence
is stable; renumbering between captures is what `raw.sha256` pins against.

## Troubleshooting

| symptom | cause / fix |
|---|---|
| `collect` times out or returns nothing | wrong IP, firewalled UDP/161 (SNMP) / TCP/80 (web), or the device restricts source addresses — scope its ACL to your audit host. Try one device: `rsgen collect <name>` |
| SNMP answers but `evidence.json` has 0 MAC rows | firmware doesn't expose Q-BRIDGE-MIB (common on cheap boxes). If the web UI shows a MAC table, switch that device to the `web` driver |
| All ports render down | wrong community silently drops walks on some agents (they return nothing rather than an error); or ifTable admin/oper fields differ — check `raw/<dev>.snmp.json` |
| PoE dot missing or has no watts | dot needs on/off from `poe_mibs`/`private_mibs`; watts only from aruba-mas or the web driver's PoE page. Cisco AT-MIB gives state only — that's expected, not a bug |
| Every web page redirects to login | wrong auth style — flip `md5-cat` ↔ `b64-colon`; some firmwares need the optional login POST (`login_page`, see module docstring) |
| `check` fails after you edited segments | errors list every problem at once with `panel.segments[i].field` paths and did-you-mean hints; fix all, rerun. The spec grammar is the same one `python3 -m rackscape --check` uses |
| Specs changed between runs | expected if the network changed — that's the audit working. Pin what you audited with `rsgen manifest`; diff `raw.sha256` to see exactly which capture moved |

## Known gaps / ideas

* SNMPv3 PRIV (AES) — needs crypto outside the standard library; authNoPriv only.
* LLDP/ARP land in raw dumps but don't yet auto-place blocks or cross-check
  wiring between panels.
* the `api` driver is generic by design; real platforms deserve small curated
  config presets (and first-contact bug fixes) — see the status matrix above.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Parses synthetic firmware fixtures, checks evidence normalization, spec
determinism, trunk tokens, inventory validation, and validates generated
specs through the rackscape engine itself. Standard library only, Python ≥ 3.8.
