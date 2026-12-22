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

## Quick start

```bash
cp inventory.example.json inventory.json       # describe YOUR rack (see schema below)
export RSGEN_TOR_SNMP_RO=...  RSGEN_TOR_WEB_PW=...   # creds live in env, never here
python3 -m rsgen collect                       # talk to devices
python3 -m rsgen build                         # evidence -> specs/
python3 -m rsgen check                         # validate against ../rackscape
```

Run from this folder. `check` finds the engine on `sys.path`, via
`$RACKSCAPE_HOME`, or automatically in the parent directory (this folder's
layout). `collect --replay` re-parses saved raw dumps instead of talking to
devices — regenerate specs after a parser fix without re-auditing.

## Drivers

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

## Inventory schema

Everything site-specific lives in `inventory.json`: `vlan_names`,
`vlan_colors`, `hosts_file` (mac→name source: `{"hosts": [{"ip","mac","rdns",
"ha":{"name"}}...]}`), and `devices[]` with a `driver` plus per-driver fields
(`ip`, `community_env` / `auth`, `segments` — passed to rackscape verbatim —
`uplink`, `core_note`, `default_untagged`). Credentials are referenced by env
var name only; no secret enters the inventory or the specs. Validation lists
every problem at once. For multi-row RJ45 grids use `top: 12` +
`sides: ["up","down"]` and let the renderer's whole-segment shift create row
clearance; do not pre-compensate row 2.

## Dense trunks become tokens

An inline `vlan_label` up to 3 VLANs / 14 chars stays text; denser ports mint
a token (`T1`) and the spec's `trunks` footer spells out the full set in
legend colors. Tokens are **global within a build** — `T1..Tn` by first
appearance of each distinct VLAN-set in (device, port-id) order — so `T1`
means the same set on every faceplate of one run. Stable while the evidence
is stable; renumbering between captures is what `raw.sha256` pins against.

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
