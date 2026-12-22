"""Web-firmware driver for cheap managed switches (HTML tables + cookie auth).

Two auth styles seen in the wild on these boxes, plus `none` for open pages:
  md5-cat    Cookie: <name>=md5(user + pass)                (RealHD / PSW8-25MG)
  b64-colon  optional POST login, then Cookie: <name>=b64("user:pass")
                                                          (MokerLink / POE-G080GM)
  none       no cookie at all

Pages fetched per device (defaults match this firmware family):
  fwd   GET  /mac.cgi?page=fwd_tbl      MAC forwarding table (No,MAC,VLAN,Type,Port)
  stats GET  /port.cgi?page=stats       port state (Port N, Enable, Link Up/Down, ...)
  pvid  GET  /vlan.cgi?page=port_based  per-port PVID (Port N, PVID, Accepted)
  poe   POST /pse_port.cgi                  PoE per port (Port N, en, On/Off, class, W, V, mA)

The HTML parsers are pure functions taking page text — unit-testable against
saved fixtures without a device.
"""
import base64, hashlib, os, re
from .. import net
from ..evidence import new_evidence, save_raw

DEFAULT_PAGES = {
    'fwd':   ('GET', '/mac.cgi?page=fwd_tbl'),
    'stats': ('GET', '/port.cgi?page=stats'),
    'pvid':  ('GET', '/vlan.cgi?page=port_based'),
    'poe':   ('POST', '/pse_port.cgi'),
}
MAC_RE = re.compile(r'^[0-9a-f]{2}([:-][0-9a-f]{2}){5}$')


def _rows(html):
    """list of cell-text lists for every <tr> containing data cells."""
    out = []
    for r in re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S):
        cells = [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', c)).strip()
                 for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', r, re.S)]
        if cells:
            out.append(cells)
    return out


def parse_fwd_tbl(html):
    """-> list of (mac_lower, vlan_str, type, port_str); header/junk rows skipped."""
    out = []
    for cells in _rows(html):
        if len(cells) >= 5 and MAC_RE.match(cells[1].replace('-', ':').lower()):
            mac = cells[1].replace('-', ':').lower()
            if cells[2].isdigit() and cells[4].isdigit():
                out.append((mac, cells[2], cells[3], cells[4]))
    return out


def parse_stats(html):
    """-> {port: 'Link Up'|'Link Down'|...}"""
    out = {}
    for cells in _rows(html):
        m = re.fullmatch(r'Port (\d+)', cells[0]) if cells else None
        if m and len(cells) >= 3:
            out[m.group(1)] = cells[2]
    return out


def parse_pse(html):
    """-> {port: {'poe': 'On'|'Off', 'watts': float|None}}"""
    out = {}
    for cells in _rows(html):
        m = re.fullmatch(r'Port (\d+)', cells[0]) if cells else None
        if not (m and len(cells) >= 5):
            continue
        w = None
        try:
            w = float(cells[4])
        except ValueError:
            pass
        out[m.group(1)] = {'poe': cells[2], 'watts': w}
    return out


def parse_pvid(html):
    """-> {port: pvid_str}"""
    out = {}
    for cells in _rows(html):
        m = re.fullmatch(r'Port (\d+)', cells[0]) if cells else None
        if m and len(cells) >= 2 and cells[1].isdigit():
            out[m.group(1)] = cells[1]
    return out


def _cookie(device):
    auth = device.get('auth') or {}
    if auth.get('style') == 'none':
        return None
    user = auth.get('user', 'admin')
    pw = os.environ.get(auth.get('password_env', ''), '') or auth.get('password', '')
    if not pw:
        raise RuntimeError(f"{device['name']}: no password "
                           f"(set ${auth.get('password_env')})")
    style = auth.get('style')
    name = auth.get('cookie_name', 'admin' if style == 'md5-cat' else 'account')
    if style == 'md5-cat':
        return name + '=' + hashlib.md5((user + pw).encode()).hexdigest()
    if style == 'b64-colon':
        return name + '=' + base64.b64encode(f'{user}:{pw}'.encode()).decode()
    raise RuntimeError(f"{device['name']}: unknown auth style {style!r}")


def collect(device, raw_dir, replay=False):
    base = f"http://{device['ip']}"
    auth = device.get('auth') or {}
    cookie = None if replay else _cookie(device)
    if not replay and auth.get('login_path'):
        data = dict(auth.get('login_data') or {})
        data.setdefault('username', auth.get('user', 'admin'))
        data.setdefault('password', os.environ.get(auth.get('password_env', ''), '')
                        or auth.get('password', ''))
        try:
            net.post(base + auth['login_path'], data, cookie=cookie)
        except Exception:
            pass   # some firmwares answer garbage on login; the cookie still works

    pages = {k: v for k, v in DEFAULT_PAGES.items()}
    for k, v in (device.get('pages') or {}).items():
        pages[k] = v

    html = {}
    saved = {}
    for key, (method, path) in pages.items():
        if replay:
            rp = (device.get('replay_pages') or {}).get(key, f"{device['name']}-{key}.html")
            rp = rp if os.path.isabs(rp) else os.path.join(raw_dir, rp)
            try:
                html[key] = open(rp, encoding='utf-8', errors='replace').read()
                saved[key] = rp
            except FileNotFoundError as e:
                html[key] = ''
                saved[key + '_err'] = str(e)
        else:
            try:
                if method == 'GET':
                    html[key] = net.get(base + path, cookie=cookie)
                else:
                    html[key] = net.post(base + path, {'page': ''}, cookie=cookie)
            except Exception as e:
                html[key] = ''
                saved[key + '_err'] = str(e)
            if html[key]:
                fn = f"switch/{device['name']}-{key}.html"
                saved[key] = save_raw(raw_dir, fn, html[key])

    ports = {}
    def pget(pid):
        return ports.setdefault(pid, {'up': False, 'learned': False, 'poe_on': False,
                                      'watts': None, 'macs': [], 'vlans': [],
                                      'untagged': None, 'tagged': [], 'flags': []})

    for mac, vlan, _typ, port in parse_fwd_tbl(html.get('fwd', '')):
        p = pget(port)
        p['macs'].append(mac)
        p['vlans'].append(vlan)
        p['learned'] = True
    for port, link in parse_stats(html.get('stats', '')).items():
        pget(port)['up'] = link == 'Link Up'
    for port, ps in parse_pse(html.get('poe', '')).items():
        p = pget(port)
        p['poe_on'] = ps['poe'] == 'On'
        p['watts'] = ps['watts']
    for port, pv in parse_pvid(html.get('pvid', '')).items():
        pget(port)['untagged'] = pv

    sources = {}
    if html.get('fwd'):
        sources['mac_table'] = '[web] fwd_tbl'
    if html.get('stats'):
        sources['port_state'] = '[web] port stats'
    if html.get('poe'):
        sources['poe'] = '[web] pse_port'
    if html.get('pvid'):
        sources['pvid'] = '[web] vlan port_based'
    sources.update(saved.get('', {}) or {})

    ev = new_evidence(device['name'], 'web', ports, sources,
                      raw={k: v for k, v in saved.items() if not k.endswith('_err')})
    if replay:
        ev['replayed'] = True
    if any(k.endswith('_err') for k in saved):
        ev['collect_errors'] = {k[:-4]: v for k, v in saved.items() if k.endswith('_err')}
    return ev
