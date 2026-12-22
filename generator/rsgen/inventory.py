"""inventory.json: the single place where anything site-specific lives.

The code knows SNMP OIDs and HTML tables; the inventory knows YOUR rack:
which devices exist, how to reach them, how their front panels are laid out,
what the VLANs mean. Emits every validation problem at once (rackscape style).

{
  "captured": "auto" | "2026-12-21",     # spec stamp; auto = collect date
  "hosts_file": "hosts.json",            # mac->name source (optional)
  "raw_dir": "raw",  "out_dir": "specs",
  "vlan_names": {"1": "LAN", ...},
  "vlan_colors": {"1": "#4a7ebb", ...},
  "devices": [
    { "name": "tor1", "driver": "snmp", "ip": "10.0.0.1",
      "community_env": "RSGEN_TOR1_RO",       # or "community": literal (test only)
      "private_mibs": "aruba-mas",            # optional vendor add-on
      "uplink": "ge25", "segments": [ ...rackscape segments... ] },

    { "name": "cheap1", "driver": "web", "ip": "10.0.0.2",
      "auth": {"style": "md5-cat|b64-colon", "user": "admin",
               "password_env": "RSGEN_CHEAP1_PW", "cookie_name": "admin",
               "login_path": "/login.cgi", "login_data": {...}},
      "pages": {"fwd": "...", "stats": "...", "pvid": "...", "poe": "..."},
      "uplink": "8", "segments": [...] },

    { "name": "hypervisor", "driver": "python", "builder": "builders/hyp.py" }
  ]
}
"""
import json, os

DRIVERS = ('snmp', 'web', 'api', 'python')
_AUTH_STYLES = ('md5-cat', 'b64-colon', 'none')


class InventoryError(ValueError):
    """inventory failed validation; str(e) lists every problem found."""


def validate_inv(inv):
    errs = []
    def err(path, msg):
        errs.append(f'{path}: {msg}')

    if not isinstance(inv, dict):
        return ['inventory: must be a JSON object']
    names = set()
    devs = inv.get('devices')
    if not isinstance(devs, list) or not devs:
        err('devices', 'must be a non-empty list')
        return errs
    for i, d in enumerate(devs):
        at = f'devices[{i}]'
        if not isinstance(d, dict):
            err(at, 'must be an object'); continue
        name = d.get('name')
        if not (isinstance(name, str) and name.strip()):
            err(at + '.name', f'must be a non-empty string, got {name!r}')
        elif name in names:
            err(at + '.name', f'duplicate device name {name!r}')
        else:
            names.add(name)
        drv = d.get('driver')
        if drv not in DRIVERS:
            err(at + '.driver', f"must be one of {', '.join(DRIVERS)}, got {drv!r}")
            continue
        if drv == 'snmp':
            if not d.get('ip'):
                err(at + '.ip', 'snmp device needs an ip')
            if d.get('version') == 3:
                if not (d.get('user_env') or d.get('user')):
                    err(at, 'snmp v3 device needs user_env (or user)')
                if d.get('auth_proto', 'sha') not in ('sha', 'md5'):
                    err(at + '.auth_proto', "must be 'sha' or 'md5'")
            elif not (d.get('community_env') or d.get('community')):
                err(at, 'snmp device needs community_env (or community for tests)')
        if drv == 'api':
            cfg = d.get('api') or {}
            if not (cfg.get('base') or d.get('ip')):
                err(at, 'api device needs api.base (or ip)')
        if drv == 'web':
            if not d.get('ip'):
                err(at + '.ip', 'web device needs an ip')
            auth = d.get('auth') or {}
            if auth.get('style') not in _AUTH_STYLES:
                err(at + '.auth.style',
                    f"must be one of {', '.join(_AUTH_STYLES)}, got {auth.get('style')!r}")
        if drv == 'python' and not d.get('builder'):
            err(at + '.builder', 'python driver needs a builder script path')
        if drv in ('snmp', 'web', 'api'):
            segs = d.get('segments')
            if not (isinstance(segs, list) and segs):
                err(at + '.segments', 'physical device needs panel segments')
    return errs


def load_inventory(path):
    with open(path) as f:
        try:
            inv = json.load(f)
        except json.JSONDecodeError as e:
            raise InventoryError(f'{path}: invalid JSON: {e}') from e
    errs = validate_inv(inv)
    if errs:
        raise InventoryError(f'{path}: {len(errs)} problem(s):\n  - ' + '\n  - '.join(errs))
    inv['_dir'] = os.path.dirname(os.path.abspath(path))
    return inv


def resolve(rel, inv, key, default):
    """Path helper: inventory-relative unless absolute."""
    p = inv.get(key, default)
    return p if os.path.isabs(p) else os.path.join(inv.get('_dir', '.'), p)
