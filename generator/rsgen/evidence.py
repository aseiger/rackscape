"""Normalized evidence model: one record per device, one entry per port.

A device evidence file (raw/<name>.evidence.json) is the ONLY thing `build`
reads about a device's live state; raw protocol dumps (SNMP OID dumps, HTML
pages) sit next to it for the audit trail. Collectors produce this shape:

{
  "device": "tor1",
  "driver": "snmp-aruba",
  "collected": "2026-12-21T20:01:13",        # local time of capture
  "sources": {"mac_table": "[N] Q-BRIDGE fdb", "port_state": "[N] ifTable", ...},
  "ports": {
    "<pid as the panel idfmt yields>": {
       "up": true, "learned": true,          # oper link, any MAC learned
       "poe_on": true, "watts": 6.4,         # null when no PoE data
       "macs": ["aa:bb:cc:dd:ee:ff"],        # sorted, lower case
       "vlans": ["1", "20"],                 # sorted numerically
       "untagged": "20",                     # PVID / access VLAN, or null
       "tagged": ["1"]                       # vlans minus untagged
    }
  },
  "raw": {"snmp_json": "raw/tor1.snmp.json"}   # audit pointers, optional
}

All lists sorted; writers use dump_evidence() so bytes are stable for a
given capture.
"""
import json, os, hashlib, datetime


def _vkey(v):
    try:
        return (0, int(v))
    except (TypeError, ValueError):
        return (1, str(v))


def normalize_ports(ports):
    """Sort macs/vlans everywhere; ints to str for vlan-ish fields. Idempotent."""
    out = {}
    for pid, st in ports.items():
        st = dict(st)
        st['macs'] = sorted({str(m).lower() for m in st.get('macs', [])})
        st['vlans'] = sorted({str(v) for v in st.get('vlans', [])}, key=_vkey)
        un = st.get('untagged')
        st['untagged'] = str(un) if un not in (None, '') else None
        # tagged = everything seen on the port minus the untagged/native VLAN,
        # union anything the collector marked tagged explicitly
        tg = {str(v) for v in st.get('tagged', [])} | set(st['vlans'])
        if st['untagged']:
            tg.discard(st['untagged'])
        st['tagged'] = sorted(tg, key=_vkey)
        out[pid] = st
    return out


def new_evidence(device, driver, ports, sources, raw=None, when=None):
    return {
        'device': device,
        'driver': driver,
        'collected': (when or datetime.datetime.now().isoformat(timespec='seconds')),
        'sources': sources,
        'ports': normalize_ports(ports),
        'raw': raw or {},
    }


def dump_evidence(ev):
    return json.dumps(ev, indent=1, sort_keys=True) + '\n'


def save_evidence(ev, raw_dir):
    os.makedirs(raw_dir, exist_ok=True)
    path = os.path.join(raw_dir, f"{ev['device']}.evidence.json")
    with open(path, 'w') as f:
        f.write(dump_evidence(ev))
    return path


def load_evidence(device, raw_dir):
    path = os.path.join(raw_dir, f'{device}.evidence.json')
    with open(path) as f:
        return json.load(f)


def save_raw(raw_dir, name, content):
    """Persist a raw protocol dump (text); returns relative path for ev['raw']."""
    os.makedirs(raw_dir, exist_ok=True)
    path = os.path.join(raw_dir, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = 'wb' if isinstance(content, bytes) else 'w'
    with open(path, mode) as f:
        f.write(content)
    return path


def manifest(raw_dir):
    """sha256 of every raw file (cookies excluded) — re-audits are diff-verifiable."""
    lines = []
    for root, _dirs, files in os.walk(raw_dir):
        for fn in sorted(files):
            if fn.endswith(('.cookies', '.cookie')):
                continue
            p = os.path.join(root, fn)
            h = hashlib.sha256(open(p, 'rb').read()).hexdigest()
            lines.append(f'{h}  {os.path.relpath(p, raw_dir)}')
    return '\n'.join(sorted(lines, key=lambda l: l.split()[1])) + '\n'
