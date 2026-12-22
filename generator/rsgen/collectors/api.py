"""Generic JSON-API driver — the shape for switches whose management plane is
a REST/JSON endpoint rather than SNMP or HTML tables.

⚠ STATUS: HTTP plumbing, auth header, path extraction and evidence mapping
ARE tested — against a local fixture server (tests/test_drivers_new.py).
What is UNTESTED is every real platform: no vendor API has been audited with
this driver yet. Endpoint paths, field names and value semantics in the wild
WILL differ; the map below is how you tell this driver about yours.

Inventory config:

  { "name": "ap-controller", "driver": "api",
    "api": {
      "base": "https://192.0.2.5:8443",        # or "ip": "..." + default path
      "path": "/api/v1/ports",
      "token_env": "RSGEN_API_TOKEN",          # -> Authorization: Bearer <tok>
      "headers": {"X-Magic": "switchbox"},     # extra static headers (no secrets)
      "verify_tls": false,                     # self-signed gear; default true
      "ports_path": "data.ports",              # dotted path to the port list
      "fields": {                              # dotted paths RELATIVE to a port obj
        "id": "name", "up": "link.up", "vlans": "vlans",
        "macs": "clients[].mac", "untagged": "nativeVlan",
        "poe": "poe.enabled", "watts": "poe.watts"
      }
    }, ... }

A path segment ending `[]` flattens one list level, so `clients[].mac`
collects the mac of every entry. Missing paths degrade to absent facts — one
odd port object must never kill the capture. The raw JSON body is saved for
the audit trail; `--replay` re-reads it (api/<name>.json or api.replay_file).
"""
import json, os, ssl, urllib.request
from ..evidence import new_evidence, save_raw


def _get(obj, path):
    """follow a dotted path over dict(s); a segment ending [] flattens that
    level. Returns a scalar when exactly one value matches, else a list,
    else None when the path is absent."""
    if not path:
        return None
    curs = [obj]
    for seg in path.split('.'):
        flat = seg.endswith('[]')
        if flat:
            seg = seg[:-2]
        nxt = []
        for c in curs:
            if isinstance(c, dict) and seg in c:
                v = c[seg]
                nxt.extend(v if flat and isinstance(v, list) else [v])
        curs = nxt
        if not curs:
            return None
    return curs[0] if len(curs) == 1 else curs


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def collect(device, raw_dir, replay=False):
    cfg = device.get('api') or {}
    base = cfg.get('base') or f"http://{device['ip']}"
    url = base + cfg.get('path', '/ports')
    headers = dict(cfg.get('headers') or {})
    tok_env = cfg.get('token_env')
    if tok_env:
        tok = os.environ.get(tok_env, '')
        if not tok:
            raise RuntimeError(f"{device['name']}: no API token (set ${tok_env})")
        headers['Authorization'] = 'Bearer ' + tok

    if replay:
        rp = cfg.get('replay_file') or f"api/{device['name']}.json"
        rp = rp if os.path.isabs(rp) else os.path.join(raw_dir, rp)
        body = open(rp, encoding='utf-8', errors='replace').read()
    else:
        req = urllib.request.Request(url, headers=headers)
        ctx = None
        if not cfg.get('verify_tls', True):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=10, context=ctx) as r:
            body = r.read().decode('utf-8', 'replace')
        save_raw(raw_dir, f"api/{device['name']}.json", body)

    doc = json.loads(body)
    ports_obj = doc
    for seg in (cfg.get('ports_path') or '').split('.'):
        if not seg:
            continue
        if isinstance(ports_obj, dict) and seg in ports_obj:
            ports_obj = ports_obj[seg]
        else:
            ports_obj = None
            break
    fields = cfg.get('fields') or {}
    ports = {}
    for po in _as_list(ports_obj):
        if not isinstance(po, dict):
            continue
        pid = _get(po, fields.get('id', 'id'))
        if pid is None:
            continue
        macs = [m for m in _as_list(_get(po, fields.get('macs'))) if isinstance(m, str)]
        vlans = [str(v) for v in _as_list(_get(po, fields.get('vlans')))
                 if isinstance(v, (str, int))]
        untagged = _get(po, fields.get('untagged'))
        watts = _get(po, fields.get('watts'))
        ports[str(pid)] = {
            'up': bool(_get(po, fields.get('up', 'up'))),
            'learned': bool(macs),
            'poe_on': bool(_get(po, fields.get('poe', 'poe'))),
            'watts': float(watts) if isinstance(watts, (int, float)) else None,
            'macs': macs, 'vlans': vlans,
            'untagged': str(untagged) if untagged is not None else None,
            'tagged': [], 'flags': [],
        }

    ev = new_evidence(device['name'], 'api', ports,
                      {'all': f'[api] {url}'},
                      raw={'api_json': f"api/{device['name']}.json"})
    if replay:
        ev['replayed'] = True
    return ev
