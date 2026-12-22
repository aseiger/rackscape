#!/usr/bin/env python3
"""Generic faceplate RENDERER. Knows nothing about evidence or switch models —
it draws any spec dict (see build_face_spec.py for the schema).

spec = {
  name, title, captured,
  legend_vlans: {"1": "LAN", ...}, vlan_colors: {"1": "#4a7ebb", ...},
  panel: { rows: 1|2, uplink: <pid>, segments: [...] }        # physical panel
     | { kind: "virtual", ports: [{name, lab, w, color, kind, gap}] }  # logical panel
  ports: { <pid>: {up, learned, poe_on, watts, vlan_label, vlan_color,
                   block: {kind: dev|core|nomac, lines: [[n,ips],...], tag}} }
}
Physical segment kinds: rj45 {n,start,idfmt,row,side}, sfp_row {n,start,idfmt,up,
vcenter,label,side}, lcd, gap {px}.
"""
import json, html, subprocess, re, glob, os

def esc(s): return html.escape(str(s), quote=True)

GAP = 30      # horizontal gap between block slots
LANE = 3      # px between connector lanes
PAD_TOP = 108 # space for title+legend above top blocks

import difflib


class SpecError(ValueError):
    """Spec failed validation; str(e) lists every problem found."""


def _didyoumean(word, options):
    m = difflib.get_close_matches(str(word), list(options), n=1, cutoff=0.5)
    return f"; did you mean {m[0]!r}?" if m else ""


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate(spec):
    """Return list of human-readable error strings for spec (empty = valid)."""
    errs = []
    def err(path, msg):
        errs.append(f"{path}: {msg}")

    if not isinstance(spec, dict):
        return [f"spec: must be a JSON object, got {type(spec).__name__}"]
    for k in ('name', 'panel'):
        if k not in spec:
            err('spec', f"missing required key {k!r}")
    if errs:
        return errs
    if not isinstance(spec['name'], str) or not spec['name'].strip():
        err('name', f"must be a non-empty string, got {spec['name']!r}")

    panel = spec['panel']
    if not isinstance(panel, dict):
        err('panel', f"must be an object, got {type(panel).__name__}")
        return errs
    segs = panel.get('segments')
    vports = panel.get('ports')
    if panel.get('kind') == 'virtual' or (segs is None and vports is not None):
        if not isinstance(vports, list) or not vports:
            err('panel.ports', 'virtual panel needs a non-empty "ports" list')
        else:
            for i, p in enumerate(vports):
                at = f'panel.ports[{i}]'
                if not isinstance(p, dict):
                    err(at, f"must be an object, got {type(p).__name__}"); continue
                if 'name' not in p:
                    err(at, "missing required key 'name'")
                if 'lines' in p and not (isinstance(p['lines'], list) and all(
                        isinstance(l, list) and len(l) == 2 and all(isinstance(c, str) for c in l)
                        for l in p['lines'])):
                    err(at + ".lines", "must be a list of [name, ips] string pairs")
                if 'w' in p and not _num(p['w']):
                    err(at + '.w', f"must be a number, got {p['w']!r}")
        return errs

    if segs is None:
        err('panel', "needs either 'segments' (physical) or kind 'virtual' with 'ports'")
        return errs
    if not isinstance(segs, list) or not segs:
        err('panel.segments', 'must be a non-empty list')
        return errs

    known_kinds = ('rj45', 'cage', 'lcd', 'block', 'gap')
    seen_ids, port_owner = set(), {}
    for i, seg in enumerate(segs):
        at = f'panel.segments[{i}]'
        if not isinstance(seg, dict):
            err(at, f"must be an object, got {type(seg).__name__}"); continue
        kind = seg.get('kind')
        if kind is None:
            err(at, f"missing 'kind' (one of {', '.join(known_kinds)})"); continue
        if kind not in known_kinds:
            err(at + '.kind', f"unknown segment kind {kind!r}{_didyoumean(kind, known_kinds)}"); continue
        if seg.get('id'):
            seen_ids.add(seg['id'])
        al = seg.get('align_left')
        if al is not None and al not in seen_ids:
            err(at + '.align_left', f"references {al!r}, which no earlier segment defines")
        if kind == 'gap':
            if not _num(seg.get('px')):
                err(at + '.px', f"gap needs a numeric px, got {seg.get('px')!r}")
            continue
        if kind == 'lcd':
            lines = seg.get('lines', [])
            if not (isinstance(lines, list) and all(isinstance(x, str) for x in lines)):
                err(at + '.lines', f"must be a list of strings, got {lines!r}")
            continue
        if kind == 'block':
            for kk in ('w', 'h'):
                if kk in seg and not _num(seg[kk]):
                    err(at + '.' + kk, f"must be a number, got {seg[kk]!r}")
            continue
        # rj45 / cage
        n = seg.get('n')
        if not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
            err(at + '.n', f"{kind} needs an integer n >= 1, got {n!r}")
            continue
        cols = seg.get('cols', n)
        if not (isinstance(cols, int) and not isinstance(cols, bool) and cols >= 1):
            err(at + '.cols', f"must be an integer >= 1, got {cols!r}")
        start = seg.get('start', 1)
        if not (isinstance(start, int) and not isinstance(start, bool)):
            err(at + '.start', f"must be an integer, got {start!r}")
        idfmt = seg.get('idfmt', '{}')
        if not isinstance(idfmt, str):
            err(at + '.idfmt', f"must be a string like 'ge{{}}', got {idfmt!r}")
        elif idfmt.count('{}') != 1:
            err(at + '.idfmt', f"must contain exactly one '{{}}' placeholder, got {idfmt!r}")
        if kind == 'cage':
            t = seg.get('type', 'sfp')
            if t not in GEO:
                err(at + '.type', f"unknown cage type {t!r}{_didyoumean(t, sorted(GEO))}")
            orient = seg.get('orient', 'row')
            if orient not in ('row', 'col'):
                err(at + '.orient', f"must be 'row' or 'col', got {orient!r}")
            up = seg.get('up', -1)
            if not (isinstance(up, int) and not isinstance(up, bool)):
                err(at + '.up', f"must be an integer cage index, got {up!r}")
        sides = seg.get('sides')
        if sides is not None:
            nrows = -(-n // cols) if kind == 'rj45' else (1 if seg.get('orient') != 'col' else n)
            if not (isinstance(sides, list) and len(sides) >= nrows):
                err(at + '.sides', f"needs a list of {nrows} 'up'/'down' entries, got {sides!r}")
        for label, sv in ((None, sides), ('side', seg.get('side'))):
            if sv is None:
                continue
            vals = sv if isinstance(sv, list) else [sv]
            for v in vals:
                if v not in ('up', 'down'):
                    p2 = at + '.sides' if label is None else at + '.side'
                    err(p2, f"must be 'up' or 'down', got {v!r}")
        # duplicate ids across the panel
        try:
            for j in range(n):
                pid = idfmt.format(start + j) if isinstance(idfmt, str) else None
                if pid is None:
                    break
                if pid in port_owner:
                    err(at, f"port id {pid!r} already defined by panel.segments[{port_owner[pid]}]")
                    break
                port_owner[pid] = i
        except (IndexError, KeyError):
            pass

    ports = spec.get('ports', {})
    if not isinstance(ports, dict):
        err('ports', f"must be an object keyed by port id, got {type(ports).__name__}")
    else:
        known_block = ('dev', 'core', 'nomac')
        for pid, st in ports.items():
            at = f"ports[{pid!r}]"
            if not isinstance(st, dict):
                err(at, f"must be an object, got {type(st).__name__}"); continue
            known_st = {'up', 'learned', 'poe_on', 'watts', 'vlan_label', 'vlan_color', 'block'}
            for kk in st:
                if kk not in known_st:
                    err(at + '.' + kk, f"unknown port key {kk!r}{_didyoumean(kk, sorted(known_st))}")
            for kk in ('up', 'learned', 'poe_on'):
                if kk in st and not isinstance(st[kk], bool):
                    err(at + '.' + kk, f"must be true/false, got {st[kk]!r}")
            if 'watts' in st and st['watts'] is not None and not _num(st['watts']):
                err(at + '.watts', f"must be a number or null, got {st['watts']!r}")
            blk = st.get('block')
            if blk is not None:
                if not isinstance(blk, dict):
                    err(at + '.block', f"must be an object, got {type(blk).__name__}")
                    continue
                for kk in blk:
                    if kk not in ('kind', 'lines', 'tag'):
                        err(at + '.block.' + kk, f"unknown block key {kk!r}{_didyoumean(kk, ['kind', 'lines', 'tag'])}")
                bk = blk.get('kind')
                if bk not in known_block:
                    err(at + '.block.kind', f"unknown block kind {bk!r}{_didyoumean(bk, known_block)}")
                lines = blk.get('lines')
                if not (isinstance(lines, list) and lines and all(
                        isinstance(l, list) and 1 <= len(l) <= 2 and all(isinstance(c, str) for c in l)
                        for l in lines)):
                    err(at + '.block.lines',
                        f"must be a non-empty list of [name, ips] string pairs, got {lines!r}")
    tr = spec.get('trunks')
    if tr is not None:
        if not isinstance(tr, dict):
            err('trunks', f"must be an object mapping token -> VLAN list, got {type(tr).__name__}")
        else:
            for tok, v in tr.items():
                if not (isinstance(v, str) or
                        (isinstance(v, list) and v and all(isinstance(x, str) for x in v))):
                    err(f'trunks[{tok!r}]', "must be a string or a non-empty list of strings")
    # cross-reference: state must attach to a real panel port; uplink must exist
    for pid in ports:
        if pid not in port_owner:
            err(f"ports[{pid!r}]", "no such panel port" + _didyoumean(pid, sorted(port_owner))
                + "; ids come from each segment's idfmt+start")
    up = spec['panel'].get('uplink')
    if up is not None and up not in port_owner:
        err('panel.uplink', f"no such port id {up!r}" + _didyoumean(up, sorted(port_owner)))
    return errs


def port(spec, pid):
    return spec.get('ports', {}).get(pid, {})

# ---------------- connector geometry (natural units, scaled uniformly by S) ----------------
GEO = {'rj45':   dict(w=44,  h=34, pitch=50,  row_pitch=48),
       'sfp':    dict(w=58,  h=22, pitch=64),
       'sfp+':   dict(w=58,  h=22, pitch=64),
       'qsfp':   dict(w=96,  h=30, pitch=102),
       'qsfp28': dict(w=96,  h=30, pitch=102),
       'qsfp-dd':dict(w=100, h=34, pitch=106),
       'osfp':   dict(w=78,  h=26, pitch=84)}

def _grid(seg):
    """rj45 segment -> (n_lines, cols). cols defaults to n (single line)."""
    cols = seg.get('cols', seg['n'])
    return -(-seg['n'] // cols), cols

def _cage_size(seg):
    g = GEO.get(seg.get('type', 'sfp'), GEO['sfp'])
    return g['w'], g['h'], g['pitch']

def _row_pitch(seg):
    """Vertical pitch between rows of an rj45 grid. With 3+ rows the per-row
    number labels (drawn ~15 units under each row) need room in the gap."""
    nr, _ = _grid(seg)
    return GEO['rj45']['row_pitch'] if nr < 3 else 58

def _rj_shift(seg):
    """Downward shift (natural units) so EVERY 'up' row in the segment keeps its
    >=30 label clearance — and the rows below move with it, preserving pitch."""
    nr, _ = _grid(seg)
    sides = seg.get('sides') or [seg.get('side', 'down')] * nr
    top = seg.get('top', 12)
    rp = _row_pitch(seg)
    need = [30 - (top + gi * rp) for gi in range(nr) if sides[gi] == 'up']
    return max(need) if need else 0

def _seg_bottom(seg, base_h, delta=0):
    """natural-space bottom extent of a segment (for chassis height + vcentering)"""
    k = seg['kind']
    if k == 'lcd':
        return seg.get('top', 6) + delta + seg.get('h', 42)
    if k == 'block':
        return seg.get('top', 12) + delta + seg.get('h', 30) + 11
    if k == 'rj45':
        nr, _ = _grid(seg)
        sides = seg.get('sides') or [seg.get('side', 'down')] * nr
        top = seg.get('top', 12) + _rj_shift(seg) + delta
        lab = 15 if 'down' in sides else 0
        return top + (nr - 1) * _row_pitch(seg) + GEO['rj45']['h'] + lab
    if k == 'cage':
        w, h, pitch = _cage_size(seg)
        cols = 1 if seg.get('orient') == 'col' else seg.get('cols', seg['n'])
        nr = -(-seg['n'] // cols)
        if seg.get('vcenter'): return base_h
        return (seg.get('top', 12 if seg.get('orient') == 'col' else 18) + delta
                + nr * h + (nr - 1) * 22 + 13)
    return 0

def _resolve_tops(segs):
    """Per-segment natural-unit top shifts so no two overlapping-x segments collide.
    The 'up' row clamp (top>=30) can otherwise push into a separately-specified
    lower row; specs need not know about it — the engine guarantees clearance."""
    ROWGAP = 14                      # same visual gap as row_pitch - port height
    anchors, x = {}, 0.0
    placed, deltas = [], []
    for seg in segs:
        k = seg['kind']
        if k == 'gap':
            deltas.append(0); x += seg['px']; continue
        if seg.get('align_left') in anchors:
            x = anchors[seg['align_left']]
        if seg.get('id'):
            anchors[seg['id']] = x
        rects, w = [], 0.0
        if k == 'rj45':
            nr, cols = _grid(seg)
            sides = seg.get('sides') or [seg.get('side', 'down')] * nr
            g = GEO['rj45']
            w = cols * g['pitch']
            rp = _row_pitch(seg)
            t0 = seg.get('top', 12) + _rj_shift(seg)
            for gi in range(nr):
                t = t0 + gi * rp
                rects.append((t, t + g['h']))
        elif k == 'cage':
            w0, h0, pitch0 = _cage_size(seg)
            cols = 1 if seg.get('orient') == 'col' else seg.get('cols', seg['n'])
            nr = -(-seg['n'] // cols)
            w = cols * pitch0
            if not seg.get('vcenter'):        # vcenter floats; it never stacks rows
                t = seg.get('top', 12 if seg.get('orient') == 'col' else 18)
                rects.append((t, t + nr * h0 + (nr - 1) * 22))
        elif k == 'lcd':
            w, t = 96.0, seg.get('top', 6)
            rects.append((t, t + seg.get('h', 42)))
        elif k == 'block':
            w = seg.get('w', 30)
            t = seg.get('top', 12)
            rects.append((t, t + seg.get('h', 30)))
        d = 0.0
        if rects:
            need = 0.0
            for (px0, px1, prs) in placed:
                if x < px1 - 0.5 and px0 < x + w - 0.5:
                    for (_pt, pb) in prs:
                        for (pt, _pb) in rects:
                            need = max(need, pb + ROWGAP - pt)
            d = max(0.0, need)
            placed.append((x, x + w, [(t + d, b + d) for (t, b) in rects]))
        deltas.append(d)
        x += w + (seg.get('gap_after', 8) if k == 'block' else 0)
    return deltas

def draw_panel(spec, y_base, x_off=0, S=1.0):
    """Uniform scale S of the whole physical panel graphic.
    Segment kinds: rj45 {n,start,idfmt,cols,top,sides,side,poe,uplink,id,align_left},
    cage {type:sfp|sfp+|qsfp|qsfp28|qsfp-dd|osfp, orient:row|col, n,start,idfmt,up,
    vcenter,label,side}, lcd {lines,h,top}, block {w,h,label,fill,stroke,top}, gap {px}.
    returns anchors {pid:(exit_x, top, bottom, side)}, cells, width, chassis_h"""
    pan = spec['panel']; segs = pan['segments']
    deltas = _resolve_tops(segs)
    # pass A: content height from non-vcenter segments (for vcenter + chassis height)
    base_h = 40
    for i, seg in enumerate(segs):
        if not (seg.get('kind') == 'cage' and seg.get('vcenter')):
            base_h = max(base_h, _seg_bottom(seg, base_h, deltas[i]))
    # pass B: draw left->right
    cells, px, x = [], {}, 60 + x_off
    right_edge = 40 + x_off
    anchors_x = {}
    for i, seg in enumerate(segs):
        di = deltas[i]
        k = seg['kind']
        if k == 'gap':
            x += seg['px'] * S; continue
        if seg.get('align_left') in anchors_x:
            x = anchors_x[seg['align_left']]
        if seg.get('id'):
            anchors_x[seg['id']] = x
        if k == 'lcd':
            h = seg.get('h', 42) * S
            ly = y_base + (seg.get('top', 6) + di) * S
            cells.append(f'<rect x="{x}" y="{ly}" width="{96*S}" height="{h}" rx="3" fill="#0d2b1c" stroke="#3a5f4b"/>')
            for j, line in enumerate(seg.get('lines', [])):
                cells.append(f'<text x="{x+8*S}" y="{ly+(14+j*14)*S}" font-size="{9*S}" fill="#7fd6a2" font-family="ui-monospace,Consolas,monospace">{esc(line)}</text>')
            for i in range(min(4, int(seg.get('buttons', 4)))):
                cells.append(f'<rect x="{x+8*S+i*16*S}" y="{ly+h-16*S}" width="{10*S}" height="{6*S}" rx="1" fill="#2c4a3a"/>')
            right_edge = max(right_edge, x + 96*S); x += 96*S; continue
        if k == 'block':
            bw, bh = seg.get('w', 30)*S, seg.get('h', 30)*S
            by = y_base + (seg.get('top', 12) + di) * S
            cells.append(f'<rect x="{x}" y="{by}" width="{bw}" height="{bh}" rx="3" fill="{seg.get("fill","#f4f4f4")}" stroke="{seg.get("stroke","#999")}"/>')
            if seg.get('label'):
                cells.append(f'<text x="{x+bw/2}" y="{by+bh+11}" font-size="9" text-anchor="middle" fill="#555">{esc(seg["label"])}</text>')
            right_edge = max(right_edge, x + bw); x += bw + seg.get('gap_after', 8)*S; continue
        if k == 'rj45':
            nr, cols = _grid(seg)
            g = GEO['rj45']
            sides = seg.get('sides') or [seg.get('side', 'down')] * nr
            x_line = x
            rp = _row_pitch(seg)
            top_base = seg.get('top', 12) + _rj_shift(seg)
            for gi in range(nr):
                ry = y_base + (top_base + di + gi * rp) * S
                side = sides[gi]
                xx = x_line
                for ci in range(cols):
                    idx = (ci * nr + gi) if seg.get('order') == 'col' else (gi * cols + ci)
                    if idx >= seg['n']: break
                    num = seg.get('start', 1) + idx
                    pid = seg.get('idfmt', '{}').format(num)
                    st = port(spec, pid)
                    uplink = pid == pan.get('uplink') or seg.get('uplink')
                    fill = '#fff3cd' if uplink else ('#e8f5e9' if st.get('up') and st.get('learned') else
                           ('#f4faf4' if st.get('up') else '#fafafa'))
                    stroke = '#c9a227' if uplink else ('#2e7d32' if st.get('up') else '#bbb')
                    pw, ph = g['w']*S, g['h']*S
                    po = xx + (g['pitch']*S - pw)/2
                    cells.append(f'<rect x="{po}" y="{ry}" width="{pw}" height="{ph}" rx="{4*S}" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
                    cells.append(f'<rect x="{po+9*S}" y="{ry+7*S}" width="{26*S}" height="{20*S}" rx="{2*S}" fill="#fff" stroke="{stroke}" stroke-width="0.8"/>')
                    laby = ry - max(7, 8*S) if side == 'up' else ry + ph + max(12, 15*S)
                    cells.append(f'<text x="{po+pw/2}" y="{laby}" font-size="10" text-anchor="middle" fill="#333" stroke="#fff" stroke-width="3" paint-order="stroke fill">{num}</text>')
                    if st.get('vlan_label'):
                        vlab = str(st['vlan_label']); vfs = max(7.5, 8.5*S)
                        dotz = 13 * S if st.get('poe_on') else 0   # keep clear of PoE badge
                        avail = pw - dotz - 4
                        need = len(vlab) * vfs * 0.58
                        if need > avail: vfs = max(4.5, vfs * avail / need)
                        cells.append(f'<text x="{po+(pw-dotz)/2}" y="{ry+ph-4*S}" font-size="{vfs:.1f}" text-anchor="middle" fill="{st.get("vlan_color","#667")}" stroke="#fff" stroke-width="2.5" paint-order="stroke fill">{esc(vlab)}</text>')
                    if st.get('poe_on'):
                        r = max(6, 6*S)
                        cells.append(f'<circle cx="{po+pw-4*S}" cy="{ry-3}" r="{r}" fill="#e07b00"/>'
                                     f'<text x="{po+pw-4*S}" y="{ry}" font-size="{7.5*min(S,1.6)}" text-anchor="middle" fill="#fff">PoE</text>')
                    px[pid] = (po + pw/2, ry, ry + ph, side)
                    right_edge = max(right_edge, po + pw)
                    xx += g['pitch'] * S
            x = x_line + cols * g['pitch'] * S
        if k == 'cage':
            w0, h0, pitch0 = _cage_size(seg)
            cols = 1 if seg.get('orient') == 'col' else seg.get('cols', seg['n'])
            nr = -(-seg['n'] // cols)
            grid_h = nr * h0 + (nr - 1) * 22
            top0 = (base_h - grid_h) / 2 if seg.get('vcenter') \
                else seg.get('top', 12 if cols == 1 else 18) + di
            x_line = x
            order = seg.get('order', 'row')
            seq = list(range(seg['n'])) if order != 'col' else \
                  [ci * nr + gi for gi in range(nr) for ci in range(cols)]
            positions = {}
            for gi in range(nr):
                for ci in range(cols):
                    idx = (ci * nr + gi) if order == 'col' else (gi * cols + ci)
                    if idx < seg['n']:
                        positions[idx] = (gi, ci)
            for i in seq:
                num = seg.get('start', 1) + i
                pid = seg.get('idfmt', '{}').format(num)
                st = port(spec, pid)
                uplink = (i == seg.get('up', -1)) or pid == pan.get('uplink') or seg.get('uplink')
                fill = '#fff3cd' if uplink else ('#e3f2fd' if st.get('up') else '#fafafa')
                stroke = '#c9a227' if uplink else ('#1565c0' if st.get('up') else '#bbb')
                gi, ci = positions[i]
                sy = y_base + (top0 + gi * (h0 + 22)) * S
                so = x_line + ci * pitch0 * S + (pitch0*S - w0*S)/2 + (3*S if cols == 1 else 0)
                swd, shd = w0*S, h0*S
                cells.append(f'<rect x="{so}" y="{sy}" width="{swd}" height="{shd}" rx="{3*S}" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>')
                cells.append(f'<rect x="{so+6*S}" y="{sy+5*S}" width="{(w0-12)*S}" height="{max(10,(h0-10))*S}" rx="{1.5*S}" fill="#fff" stroke="{stroke}" stroke-width="0.8"/>')
                lab = seg.get('label') if i == 0 and seg.get('label') else num
                cells.append(f'<text x="{so+swd/2}" y="{sy+shd+max(10, 13*S)}" font-size="9.5" text-anchor="middle" fill="#333" stroke="#fff" stroke-width="3" paint-order="stroke fill">{esc(lab)}</text>')
                if st.get('vlan_label'):
                    vlab = str(st['vlan_label']); vfs = max(7.5, 8.5*S)
                    need = len(vlab) * vfs * 0.58
                    if need > swd - 3: vfs = max(4.5, vfs * (swd - 3) / need)
                    cells.append(f'<text x="{so+swd/2}" y="{sy+shd-3*S}" font-size="{vfs:.1f}" text-anchor="middle" fill="{st.get("vlan_color","#667")}" stroke="#fff" stroke-width="2.5" paint-order="stroke fill">{esc(vlab)}</text>')
                px[pid] = (so + swd/2, sy, sy + shd, seg.get('side', 'down'))
                right_edge = max(right_edge, so + swd)
            x = x_line + cols * pitch0 * S
    chassis_h = (base_h + 14) * S
    return px, cells, right_edge + 20 - 40 - x_off, chassis_h

def draw_virtual(spec, y_base=84):
    """Logical panel: explicit port boxes laid out left-to-right."""
    ports = spec['panel']['ports']
    cells, drops, xs = [], [], []
    x = 60
    for p in ports:
        xs.append(x); x += p.get('w', 150) + p.get('gap', 10)
    cw = x - 32 + 40
    for p, px_ in zip(ports, xs):
        cx = px_ + p.get('w', 150)/2
        col = p.get('color', '#5b7fae')
        cells.append(f'<rect x="{px_}" y="{y_base+14}" width="{p.get("w",150)}" height="40" rx="6" fill="#fff" stroke="{col}" stroke-width="2"/>')
        cells.append(f'<text x="{cx}" y="{y_base+31}" font-size="11" font-weight="600" text-anchor="middle" fill="#333">{esc(p["name"])}</text>')
        cells.append(f'<text x="{cx}" y="{y_base+46}" font-size="9.5" text-anchor="middle" fill="{col}">{esc(p.get("lab",""))}</text>')
        drops.append((p['name'], cx, y_base+54, 'down', p.get('block_kind', 'dev'),
                      [tuple(l) for l in p['lines']], p.get('tag', ''), ''))
    return cells, cw, 92, drops

def measure(lines):
    maxname = max((len(n) for n, _ in lines), default=8)
    maxip = max((len(i) for _, i in lines), default=0)
    return min(380, max(150, maxname*7.2 + 26, maxip*6.4 + 24)), 26 + len(lines)*30

def draw_block(lines, bx, by, w, h, kind='dev', tag=''):
    fills = {'dev': ('#f7f9fc', '#8aa4c8'), 'core': ('#fff8e1', '#c9a227'),
             'nomac': ('#fafafa', '#ccc')}
    f, s = fills.get(kind, fills['dev'])
    parts = [f'<rect x="{bx:.0f}" y="{by:.0f}" width="{w}" height="{h}" rx="7" fill="{f}" stroke="{s}" stroke-width="1.3"/>']
    ty = 18
    for n, ips in lines:
        parts.append(f'<text x="{bx+12:.0f}" y="{by+ty:.0f}" font-size="12.5" font-weight="600" fill="#222">{esc(n)}</text>')
        if ips:
            parts.append(f'<text x="{bx+12:.0f}" y="{by+ty+13:.0f}" font-size="11" font-family="ui-monospace,Consolas,monospace" fill="#667">{esc(ips)}</text>')
        ty += 30
    if tag:
        parts.append(f'<text x="{bx+w-10:.0f}" y="{by+h-8:.0f}" font-size="10" text-anchor="end" fill="#999">{esc(tag)}</text>')
    return '\n'.join(parts)

def band_span(items):
    r, minb, maxr = None, None, None
    for ex, w in items:
        bx = ex - w/2 if r is None else max(ex - w/2, r + GAP)
        if minb is None: minb = bx
        r = bx + w; maxr = r
    return (maxr - minb) + 60 if minb is not None else 0

def build_drops(spec, anchors):
    pan = spec['panel']; drops = []
    for pid, (ex, top, bot, side) in anchors.items():
        st = port(spec, pid)
        if not st: continue
        edge = bot if side == 'down' else top
        lbl = f'{st["watts"]}W' if st.get('poe_on') and st.get('watts') else ''
        blk = st.get('block')
        if blk:
            drops.append((pid, ex, edge, side, blk['kind'],
                          [tuple(l) for l in blk['lines']], blk.get('tag', ''), lbl))
    return drops

MAX_ANGLE = 80          # default: connectors stay within this many deg of vertical
                        # (spec can override via panel.max_angle; lower = steeper/straighter lines)
SLACK = 8               # px extra separation so tests pass with margin


def _tan_limit(spec):
    import math
    a = spec.get('panel', {}).get('max_angle', MAX_ANGLE)
    try:
        a = float(a)
    except (TypeError, ValueError):
        a = MAX_ANGLE
    a = min(max(a, 15.0), 85.0)
    return math.tan(math.radians(a))


def _band_slots(grp, dims, W):
    """center-on-port packing with collision push, then band-centering; returns bx list."""
    r = None; slots = []
    for t in grp:
        ex, w = t[1], dims[id(t)][0]
        bx = ex - w/2 if r is None else max(ex - w/2, r + GAP)
        slots.append(bx); r = bx + w
    if slots:
        bandw = r - slots[0]
        c = (grp[0][1] + grp[-1][1]) / 2
        target = max(30, min(c - bandw/2, W - bandw - 30))
        shift = target - slots[0]
        slots = [b + shift for b in slots]
    return slots


def _band_dx(grp, dims, W):
    """worst horizontal travel any connector in this band must make."""
    slots = _band_slots(grp, dims, W)
    return max((abs(slots[i] + dims[id(t)][0]/2 - t[1]) for i, t in enumerate(grp)), default=0)


def render_svg(spec, cells, chassis_w, chassis_h, y_base, drops, x_off=0, up_gap=26, dn_gap=None):
    stamp = spec.get('stamp') or (f'captured {spec["captured"]}' if spec.get('captured') else '')
    vlans = spec.get('legend_vlans', {}) or {}
    vcolors = spec.get('vlan_colors', {}) or {}
    ups   = sorted([t for t in drops if t[3] == 'up'],   key=lambda t: t[1])
    downs = sorted([t for t in drops if t[3] == 'down'], key=lambda t: t[1])
    dims = {id(t): measure(t[5]) for t in drops}
    W = chassis_w + 80
    for grp in (ups, downs):
        if grp:
            W = max(W, band_span(sorted((t[1], dims[id(t)][0]) for t in grp)))
    if dn_gap is None:
        dn_gap = 14 + LANE*max(len(ups), len(downs)) + 12
    dn_start = y_base + chassis_h + dn_gap
    trunks = spec.get('trunks') or {}
    footer_h = 40 + 15 * len(trunks) if trunks else 0
    H = dn_start + max([dims[id(t)][1] for t in downs], default=0) + 50 + footer_h
    up_bottom = y_base - up_gap
    # place every block once; z-order below is lines -> cells -> dots/blocks so
    # connectors run UNDER the panel and never scribble across VLAN labels
    place = []
    for grp, block_y in ((ups, up_bottom), (downs, dn_start)):
        slots = _band_slots(grp, dims, W)
        for idx, t in enumerate(grp):
            w, h = dims[id(t)]
            bx = slots[idx]
            by = block_y - h if t[3] == 'up' else block_y
            place.append((t, bx, bx + w/2, by, w, h))
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
         '<rect width="100%" height="100%" fill="white"/>',
         '<style>text{font-family:-apple-system,"Segoe UI",Roboto,Arial,sans-serif}</style>',
         f'<text x="24" y="30" font-size="18" font-weight="700">{esc(spec.get("title",""))}</text>',
         (f'<text x="{W-24}" y="30" font-size="11" text-anchor="end" fill="#888">{esc(stamp)}</text>'
          if len(str(spec.get("title",""))) * 10.5 < W - len(stamp) * 7 - 60 else
          f'<text x="{W-24}" y="{H-14}" font-size="11" text-anchor="end" fill="#888">{esc(stamp)}</text>'),
         '<circle cx="52" cy="52" r="5" fill="#e07b00"/><text x="62" y="56" font-size="11" fill="#555">PoE (watts on line)</text>',
         '<rect x="170" y="46" width="14" height="11" rx="2" fill="#e8f5e9" stroke="#2e7d32"/><text x="190" y="56" font-size="11" fill="#555">link up + MACs</text>',
         '<rect x="292" y="46" width="14" height="11" rx="2" fill="#f4faf4" stroke="#2e7d32"/><text x="312" y="56" font-size="11" fill="#555">up, no MAC</text>',
         '<rect x="392" y="46" width="14" height="11" rx="2" fill="#fafafa" stroke="#bbb"/><text x="412" y="56" font-size="11" fill="#555">down</text>',
         '<rect x="462" y="46" width="14" height="11" rx="2" fill="#fff3cd" stroke="#c9a227"/><text x="482" y="56" font-size="11" fill="#555">uplink -> core</text>',
         ''.join(f'<rect x="{600+i*150}" y="46" width="14" height="11" rx="2" fill="{fill}" stroke="{stroke}"/>'
                 f'<text x="{620+i*150}" y="56" font-size="11" fill="#555">{esc(label)}</text>'
                 for i, (fill, stroke, label) in enumerate(spec.get('legend_extra', []))),
         ''.join(f'<rect x="{40+i*132}" y="70" width="11" height="9" rx="2" fill="{vcolors.get(str(v),"#888")}"/>'
                 f'<text x="{56+i*132}" y="78" font-size="10" fill="#555">v{v} {esc(n)}</text>'
                 for i, (v, n) in enumerate(vlans.items())),
         (f'<text x="{40+len(vlans)*132}" y="78" font-size="10" fill="#777">PVID plain · +trunked</text>' if vlans else ''),
         f'<rect x="{40+x_off}" y="{y_base}" width="{chassis_w}" height="{chassis_h}" rx="10" fill="#eceff1" stroke="#90a4ae" stroke-width="1.5"/>']
    for t, bx, cx, by, w, h in place:                     # 1. connector lines
        ex, edge_y, side, kind = t[1], t[2], t[3], t[4]
        col = {'core': '#c9a227', 'nomac': '#ccc', 'dev': '#5b7fae'}.get(kind, '#5b7fae')
        ty = by + h if side == 'up' else by               # block edge facing the panel
        s.append(f'<line x1="{ex}" y1="{edge_y}" x2="{cx:.0f}" y2="{ty:.0f}" stroke="{col}" stroke-width="{3 if kind=="core" else 1.8}" opacity="0.9"/>')
    s += cells                                            # 2. panel cells on top of lines
    for t, bx, cx, by, w, h in place:                     # 3. dots, watts, blocks topmost
        pid, ex, edge_y, side, kind, lines, tag, lbl = t
        col = {'core': '#c9a227', 'nomac': '#ccc', 'dev': '#5b7fae'}.get(kind, '#5b7fae')
        s.append(f'<circle cx="{ex}" cy="{edge_y}" r="3" fill="{col}"/>')
        if lbl:
            s.append(f'<text x="{ex+8}" y="{edge_y + (-10 if side=="up" else 30):.0f}" font-size="10.5" font-weight="600" fill="#e07b00">{esc(lbl)}</text>')
        s.append(draw_block(lines, bx, by, w, h, kind=kind, tag=tag))
    if trunks:
        fy = H - 16 - 15 * (len(trunks) - 1)
        s.append(f'<text x="40" y="{fy - 16}" font-size="11" font-weight="700" fill="#333">Trunks</text>')
        for tok, vlist in trunks.items():
            toks = vlist if isinstance(vlist, str) else ' '.join(vlist)
            s.append(f'<text x="40" y="{fy}" font-size="10.5" font-weight="700" fill="#333">{esc(tok)}</text>')
            tx = 78
            for wtok in str(toks).split():
                cid = wtok.lstrip('+v') if wtok.startswith(('+v', 'v')) else None
                col = vcolors.get(cid, '#555') if cid else '#555'
                s.append(f'<text x="{tx}" y="{fy}" font-size="10.5" fill="{col}">{esc(wtok)}</text>')
                tx += len(wtok) * 6.3 + 8
            fy += 15
    s.append('</svg>')
    return '\n'.join(s)

def render(spec, out=None):
    """spec dict -> face-<name>.svg. Returns svg path. Raises SpecError listing
    every problem if the spec is malformed."""
    errs = validate(spec)
    if errs:
        raise SpecError(f'spec {spec.get("name", "?")!r} has {len(errs)} problem(s):\n  - '
                        + '\n  - '.join(errs))
    if spec['panel'].get('kind') == 'virtual':
        cells, cw, chh, drops = draw_virtual(spec)
        V = sorted(drops, key=lambda t: t[1])
        Wv = max(cw + 80, band_span(sorted((t[1], measure(t[5])[0]) for t in V))) if V else cw + 80
        dimsV = {id(t): measure(t[5]) for t in V}
        vgap = max(26, _band_dx(V, dimsV, Wv)/_tan_limit(spec) + SLACK) if V else 26
        svg = render_svg(spec, cells, cw, chh, 84, drops, 0, dn_gap=vgap)
    else:
        S = 1.0
        for _ in range(6):
            px0, _, _, _ = draw_panel(spec, 0, 0, S)
            tmp = build_drops(spec, px0)
            for side in ('up', 'down'):
                grp = sorted((px0[t[0]][0], measure(t[5])[0]) for t in tmp if t[3] == side)
                if len(grp) >= 2:
                    need = band_span(grp) * spec['panel'].get('scale_to', 0.60)
                    pspan = grp[-1][0] - grp[0][0] + grp[0][1]
                    S = min(3.2, max(0.6, S * (need / pspan)))
        px0, _, cw0, _ = draw_panel(spec, 0, 0, S)
        tmp = build_drops(spec, px0)
        max_up_h = max([measure(t[5])[1] for t in tmp if t[3] == 'up'], default=0)
        n_up = sum(1 for t in tmp if t[3] == 'up')
        span_up = band_span(sorted((px0[t[0]][0], measure(t[5])[0]) for t in tmp if t[3] == 'up'))
        span_dn = band_span(sorted((px0[t[0]][0], measure(t[5])[0]) for t in tmp if t[3] == 'down'))
        W = max(cw0 + 80, span_up, span_dn)
        dimsT = {id(t): measure(t[5]) for t in tmp}
        upsT = sorted([t for t in tmp if t[3] == 'up'], key=lambda t: t[1])
        downsT = sorted([t for t in tmp if t[3] == 'down'], key=lambda t: t[1])
        up_gap = max(26, _band_dx(upsT, dimsT, W)/_tan_limit(spec) + SLACK) if upsT else 26
        dn_gap = max(14 + LANE*max(len(upsT), len(downsT)) + 12,
                     _band_dx(downsT, dimsT, W)/_tan_limit(spec) + SLACK) if downsT else 26
        y_base = PAD_TOP + (max_up_h + up_gap + LANE*n_up + 14 if n_up else 0)
        x_off = (W - cw0) / 2 - 40
        px, cells, cw, chh = draw_panel(spec, y_base, x_off, S)
        drops = build_drops(spec, px)
        svg = render_svg(spec, cells, cw, chh, y_base, drops, x_off, up_gap, dn_gap)
    path = out or f'face-{spec["name"]}.svg'
    open(path, 'w').write(svg)
    return path

def to_png(base):
    svg = open(base + '.svg').read(400)
    w, h = map(lambda v: int(float(v)), re.search(r'width="([0-9.]+)" height="([0-9.]+)"', svg).groups())
    subprocess.run(['google-chrome', '--headless', '--disable-gpu', '--hide-scrollbars',
                    '--force-device-scale-factor=1.6', f'--window-size={w},{h}',
                    f'--screenshot={base}.png',
                    'file://' + os.path.join(os.getcwd(), base + '.svg')], capture_output=True)
    print('rendered', base, f'{w}x{h}')

if __name__ == '__main__':
    import sys
    files = sys.argv[1:] or sorted(glob.glob('specs/*.json'))
    for f in files:
        spec = json.load(open(f))
        render(spec)
        print('built face-' + spec['name'])
    for f in files:
        to_png('face-' + json.load(open(f))['name'])
