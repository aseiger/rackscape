"""spec: inventory layout + normalized evidence -> rackscape spec dict.

Everything the renderer is NOT allowed to know (device naming, VLAN text,
which port is the core uplink, what a bp-offset means) lives here. Output is
deterministic: same evidence bytes in, same spec bytes out. Block kinds are
dev/core/nomac only — the 'acc' bridge-offset kind was removed from the
renderer engine; bp-offset ports keep the marker in their block tag instead.
"""
import importlib.util, json, os

from .evidence import load_evidence
from .naming import Naming
from .vlans import Vlans

# Dense-trunk contract agreed with the rackscape renderer: inline
# vlan_label up to 3 VLANs / 14 chars; beyond that mint a token and let the
# spec's `trunks` footer spell the set out in legend colors. Tokens are GLOBAL
# WITHIN A BUILD: T1..Tn by first appearance of each distinct VLAN-set text in
# (device, port-id) order across the run — stable for identical evidence
# (pin with `rsgen manifest`), may renumber between captures.
INLINE_MAX_VLANS = 3
INLINE_MAX_CHARS = 14


def seg_port_ids(seg):
    """port ids a rj45/cage segment yields, in panel order."""
    if seg.get('kind') not in ('rj45', 'cage'):
        return []
    idfmt = seg.get('idfmt', '{}')
    start = seg.get('start', 1)
    return [idfmt.format(start + i) for i in range(seg['n'])]


def build_switch_spec(device, ev, vlans, naming, captured):
    ports_out = {}
    uplink_pid = device.get('uplink')
    for seg in device['segments']:
        for pid in seg_port_ids(seg):
            st = ev['ports'].get(pid)
            if st is None:
                # panel port with no evidence -> renders as down, no block
                continue
            uplink = pid == uplink_pid or bool(seg.get('uplink'))
            un = st.get('untagged') or device.get('default_untagged')
            tg = [t for t in st.get('tagged', []) if t != un]
            vt, vc = vlans.label(un, tg, uplink)
            entry = {'up': bool(st['up']), 'learned': bool(st['learned']),
                     'poe_on': bool(st['poe_on']), 'watts': st.get('watts'),
                     'vlan_label': vt, 'vlan_color': vc}
            if uplink:
                n = len(st.get('macs', []))
                note = device.get('core_note',
                                  f'{n} MACs — all VLANs' if n else 'all VLANs')
                entry['block'] = {'kind': 'core', 'tag': '',
                                  'lines': [['CORE L2 SEGMENT', note]]}
            elif st.get('macs'):
                vt2, _ = vlans.label(un, tg)
                tag = vt2
                if 'bp-offset' in (st.get('flags') or []):
                    tag = ('bp-offset · ' + vt2).strip(' ·')
                entry['block'] = {'kind': 'dev', 'tag': tag,
                                  'lines': naming.devs_for(st['macs'])}
            elif st['up']:
                entry['block'] = {'kind': 'nomac', 'tag': '',
                                  'lines': [['no MAC learned', '']]}
            ports_out[pid] = entry

    legend, colors = vlans.legend()
    spec = {'name': device['name'], 'title': device.get('title', device['name']),
            'captured': captured}
    if legend:
        spec['legend_vlans'] = legend
    if colors:
        spec['vlan_colors'] = colors
    panel = {'segments': device['segments']}
    if uplink_pid:
        panel['uplink'] = uplink_pid
    spec['panel'] = panel
    spec['ports'] = ports_out
    return spec


def _run_builder(script_path, ctx):
    spec_mod = importlib.util.spec_from_file_location('rsgen_builder', script_path)
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)
    return mod.build(ctx)


def build_spec(device, inv, raw_dir, naming, vlans):
    """One device -> spec dict (dispatch on driver)."""
    if device['driver'] == 'python':
        ctx = {'device': device, 'inv': inv, 'naming': naming, 'vlans': vlans,
               'raw_dir': raw_dir,
               'evidence': lambda name: load_evidence(name, raw_dir),
               'captured': _captured(inv, None)}
        script = device['builder']
        if not os.path.isabs(script):
            script = os.path.join(inv.get('_dir', '.'), script)
        return _run_builder(script, ctx)

    ev = load_evidence(device['name'], raw_dir)
    return build_switch_spec(device, ev, vlans, naming, _captured(inv, ev))


def _captured(inv, ev):
    cap = inv.get('captured', 'auto')
    if cap != 'auto':
        return cap
    if ev and ev.get('collected'):
        return ev['collected'].split('T')[0]
    import datetime
    return datetime.date.today().isoformat()


def _trunk_candidates(spec):
    """(pid, label_text) for ports whose inline label is too dense,
    in (port-id) order — the token minting order within a device."""
    out = []
    for pid, st in sorted(spec.get('ports', {}).items()):
        lbl = st.get('vlan_label') or ''
        if not lbl or lbl == 'all':
            continue
        n = len(lbl.split())
        if n > INLINE_MAX_VLANS or len(lbl) > INLINE_MAX_CHARS:
            out.append((pid, lbl))
    return out


def apply_trunk_tokens(specs):
    """Rewrite dense labels to build-global tokens; attach `trunks` footers.
    specs: list of spec dicts in build (inventory) order. Returns same list."""
    mint = {}                      # VLAN-set text -> token, global for the run
    for spec in specs:
        used = {}
        for pid, text in _trunk_candidates(spec):
            if text not in mint:
                mint[text] = f'T{len(mint) + 1}'
            tok = mint[text]
            spec['ports'][pid]['vlan_label'] = tok
            used[tok] = text
        if used:
            spec['trunks'] = used
    return specs


def build_all(inv, raw_dir, out_dir, names=None):
    naming = Naming.load(inv.get('hosts_file'))
    vlans = Vlans(inv.get('vlan_names'), inv.get('vlan_colors'))
    devices = [d for d in inv['devices']
               if (not names or d['name'] in names) and d.get('enable') is not False]
    built = [build_spec(d, inv, raw_dir, naming, vlans) for d in devices]
    apply_trunk_tokens(built)
    written = []
    os.makedirs(out_dir, exist_ok=True)
    for device, spec in zip(devices, built):
        path = os.path.join(out_dir, f"{device['name']}.json")
        with open(path, 'w') as f:
            json.dump(spec, f, indent=1)
            f.write('\n')
        written.append((path, len(spec.get('ports', {})),
                        len(spec.get('panel', {}).get('ports', []))))
    return written
