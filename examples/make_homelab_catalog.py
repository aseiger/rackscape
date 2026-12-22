#!/usr/bin/env python3
"""Generate the home-lab catalog: faceplates of popular switches, layout-only
(no link state, no device blocks — just the panel with port numbers).

Layouts are approximated from product photos/manuals for demo purposes;
not affiliated with any vendor. Writes specs to examples/homelab/, renders
docs/img/<id>.png (needs google-chrome) and regenerates docs/index.html.
"""
import json, os, re as _re2, subprocess, sys
from glob import glob

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from rackscape.render import render  # noqa: E402

def rj(n, start=1, **kw):      return dict(kind='rj45', n=n, start=start, **kw)
def cage(n, type='sfp+', **kw):
    # give cages their own id namespace so they never collide with copper port ids
    kw.setdefault('idfmt', type.replace('+', 'p').replace('-', '_') + '{}')
    return dict(kind='cage', type=type, n=n, **kw)
def gap(px):                   return dict(kind='gap', px=px)
def lcd(lines, h=42):          return dict(kind='lcd', lines=lines, h=h)
def block(label, w=30, h=24, **kw): return dict(kind='block', label=label, w=w, h=h, **kw)

def combo_ports(n):
    """n combo ports: RJ45 with its alternate SFP cage right beside it."""
    segs = []
    for i in range(1, n + 1):
        segs += [rj(1, start=i), gap(2), cage(1, 'sfp', start=i), gap(10)]
    return segs

def paired(n_pairs):
    """GE pairs with a small gap between groups, numbered sequentially."""
    segs = []
    for i in range(n_pairs):
        segs += [rj(2, start=2 * i + 1), gap(10)]
    return segs[:-1]

# (id, name, segments)  — two-row banks use id/align_left; cages vcenter on 2-row panels
MODELS = [
 # ---------------- Ubiquiti UniFi ----------------
 ('usw-flex-25g', 'UniFi USW-Flex 2.5G',
  [rj(5, poe=True), gap(18), cage(1, 'sfp+')]),
 ('usw-lite-8-poE', 'UniFi USW-Lite-8-PoE',
  [rj(8, poe=True), gap(24), cage(1, 'sfp')]),
 ('usw-ultra', 'UniFi USW-Ultra (8×PoE)',
  [rj(8, poe=True)]),
 ('usw-pro-24-poE', 'UniFi USW-Pro-24-PoE',
  [lcd(['Pro 24', 'PoE'], h=82), gap(14),
   dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(22), cage(2, 'sfp+', vcenter=True)]),
 ('usw-pro-max-24-poE', 'UniFi USW-Pro-Max-24-PoE',
  [lcd(['Pro Max', 'PoE'], h=82), gap(14),
   dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(22), cage(2, 'sfp+', vcenter=True), gap(8), cage(1, 'qsfp', vcenter=True)]),
 ('usw-pro-xg-24-poE', 'UniFi USW-Pro-XG-24-PoE (2.5G)',
  [lcd(['Pro XG', 'PoE'], h=82), gap(14),
   dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(22), cage(4, 'sfp+', vcenter=True)]),
 # ---------------- MikroTik ----------------
 ('rb5009', 'MikroTik RB5009UG+S+IN',
  [block('console', w=34, h=30), gap(10), rj(7), gap(16), cage(1, 'sfp+'), gap(10),
   block('usb', w=24, h=16)]),
 ('crs112-8p-4s', 'MikroTik CRS112-8P-4S (LCD)',
  [lcd(['CRS112'], h=50), gap(14), rj(8, poe=True), gap(20), cage(4, 'sfp')]),
 ('crs305-1g-4s', 'MikroTik CRS305-1G-4S+IN',
  [rj(1), gap(16), cage(4, 'sfp+')]),
 ('crs309-1g-8s', 'MikroTik CRS309-1G-8S+IN',
  [block('console', w=34, h=30), gap(10), rj(1), gap(16), cage(8, 'sfp+')]),
 ('crs326-24g-2s', 'MikroTik CRS326-24G-2S+RM',
  [dict(kind='rj45', id='b', n=12, start=1, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, top=60, side='down'),
   gap(24), cage(2, 'sfp+', vcenter=True)]),
 ('crs328-24p-4s', 'MikroTik CRS328-24P-4S+RM',
  [dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(24), cage(4, 'sfp+', vcenter=True)]),
 ('crs317-16s-plus', 'MikroTik CRS317-1G-16S+RM',
  [rj(1), gap(18), cage(16, 'sfp+', cols=8, top=12)]),
 # ---------------- TP-Link ----------------
 ('tl-sg2428p', 'TP-Link TL-SG2428P (PoE)',
  [dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(24), cage(4, 'sfp', vcenter=True)]),
 ('sg3210xhp-m2', 'TP-Link SG3210XHP-M2 (PoE++, 4×SFP+ 2×2)',
  [dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(24), cage(4, 'sfp+', cols=2, top=12)]),
 ('tl-sg2210xmp-m2', 'TP-Link SG2210XMP-M2 (2.5G PoE++)',
  [block('console', w=34, h=30), gap(10), rj(8, poe=True), gap(16), cage(1, 'sfp+')]),
 # ---------------- Zyxel ----------------
 ('xgs1210-12', 'Zyxel XGS1210-12 (8×2.5G + 4GE + 2 SFP+)',
  [rj(12), gap(20), cage(2, 'sfp+')]),
 ('gs1920-24ep', 'Zyxel GS1920-24EP (PoE)',
  [dict(kind='rj45', id='b', n=12, start=1, poe=True, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, poe=True, top=60, side='down'),
   gap(24), cage(2, 'sfp+', vcenter=True)]),
 ('xs1930-12hp', 'Zyxel XS1930-12HP (10G PoE)',
  [rj(12, poe=True), gap(20), cage(2, 'sfp+')]),
 # ---------------- Aruba Instant On ----------------
 ('aruba-1930-24g', 'Aruba Instant On 1930 24G 4SFP+',
  [dict(kind='rj45', id='b', n=12, start=1, top=12, side='up'),
   dict(kind='rj45', align_left='b', n=12, start=13, top=60, side='down'),
   gap(24), cage(4, 'sfp', vcenter=True)]),
 ('aruba-1930-48g', 'Aruba Instant On 1930 48G 4SFP+',
  [dict(kind='rj45', n=48, start=1, cols=24, top=12, sides=['up', 'down']),
   gap(26), cage(4, 'sfp', vcenter=True)]),
 ('aruba-1832-8g', 'Aruba Instant On 1832 8G PoE 2SFP',
  [rj(8, poe=True), gap(20), cage(2, 'sfp')]),
 # ---------------- Cisco CBS / SG ----------------
 ('cbs250-24t-4g', 'Cisco CBS250-24T-4G',
  [rj(24), gap(24), cage(4, 'sfp')]),
 ('sg250-08hp', 'Cisco SG250-08HP (PoE)',
  [rj(8, poe=True)]),
 # ---------------- Netgear / FS ----------------
 ('gs728tpv3', 'Netgear GS728TPv3 (PoE)',
  [rj(24, poe=True), gap(24), cage(4, 'sfp')]),
 ('fs-s3900-24t4s', 'FS.com S3900-24T4S',
  [rj(24), gap(24), cage(4, 'sfp')]),
 # ---------------- four-row / unusual blocks ----------------
 ('two-row-col-order', 'Generic 24×GE — column-wise numbering (1↓2, then right)',
  [dict(kind='rj45', n=24, start=1, cols=12, top=12, sides=['up', 'down'], order='col')]),
 ('six-2x4-blocks', 'Generic 48-port — six independent 2×4 blocks (2×24 total)',
  [dict(kind='rj45', n=8, start=1,  cols=4, top=12, sides=['up', 'down']), gap(30),
   dict(kind='rj45', n=8, start=9,  cols=4, top=12, sides=['up', 'down']), gap(30),
   dict(kind='rj45', n=8, start=17, cols=4, top=12, sides=['up', 'down']), gap(30),
   dict(kind='rj45', n=8, start=25, cols=4, top=12, sides=['up', 'down']), gap(30),
   dict(kind='rj45', n=8, start=33, cols=4, top=12, sides=['up', 'down']), gap(30),
   dict(kind='rj45', n=8, start=41, cols=4, top=12, sides=['up', 'down'])]),
 ('compact-48-4row', 'Generic 48×FE — 4 rows of 12 (compact 1U)',
  [dict(kind='rj45', n=48, start=1, cols=12, top=12, sides=['up', 'up', 'down', 'down'])]),
 ('c9500-style', 'Dense 48×SFP28 (2 rows) + 6×QSFP28 (3×2)',
  [cage(48, 'sfp+', cols=24, top=12), gap(26), cage(6, 'qsfp28', cols=3, top=12)]),
 ('combo-8x25g', 'Combo box: 8×(RJ45 + SFP) pairs + 4×SFP28',
  combo_ports(8) + [gap(16), cage(4, 'sfp+')]),
 ('fg-100f-style', 'Firewall panel: console/mgmt + paired GE groups + bypass + SFP+',
  [block('console', w=34, h=30), gap(8), rj(1, idfmt='m{}'), gap(16),
   *paired(8), gap(18), cage(2, 'sfp+', start=17), gap(12), block('bypass', w=40, h=26)]),
]

def spec_for(mid, name, segs):
    return dict(name=mid, title=name, stamp='layout only — no live state',
                legend_vlans={}, vlan_colors={}, panel=dict(segments=segs), ports={})

def main():
    os.makedirs(os.path.join(ROOT, 'examples', 'homelab'), exist_ok=True)
    os.makedirs(os.path.join(ROOT, 'docs', 'img'), exist_ok=True)
    cards = []
    # hero: full-featured demo exercising every annotation type
    hero = os.path.join(ROOT, 'examples', 'full-featured.json')
    if os.path.exists(hero):
        hspec = json.load(open(hero))
        import re as _re
        hpath = render(hspec, os.path.join(ROOT, 'docs', 'img', hspec['name'] + '.svg'))
        hw, hh = map(lambda v: int(float(v)),
                     _re.search(r'width="([0-9.]+)" height="([0-9.]+)"', open(hpath).read(400)).groups())
        subprocess.run(['google-chrome', '--headless', '--disable-gpu', '--hide-scrollbars',
                        '--force-device-scale-factor=1.6', f'--window-size={hw},{hh}',
                        f'--screenshot={hpath[:-4]}.png', 'file://' + hpath], capture_output=True)
        os.remove(hpath)
        cards.append((hspec['name'], hspec['title'] + '   ★ full-featured demo'))
    for mid, name, segs in MODELS:
        spec = spec_for(mid, name, segs)
        json.dump(spec, open(os.path.join(ROOT, 'examples', 'homelab', f'{mid}.json'), 'w'), indent=1)
        svg_path = render(spec, os.path.join(ROOT, 'docs', 'img', f'{mid}.svg'))
        import re
        head = open(svg_path).read(400)
        w, h = map(lambda v: int(float(v)), re.search(r'width="([0-9.]+)" height="([0-9.]+)"', head).groups())
        subprocess.run(['google-chrome', '--headless', '--disable-gpu', '--hide-scrollbars',
                        '--force-device-scale-factor=1.6', f'--window-size={w},{h}',
                        f'--screenshot={svg_path[:-4]}.png', 'file://' + svg_path], capture_output=True)
        os.remove(svg_path)
        cards.append((mid, name))
        print('rendered', mid)
    # index page
    html = ['<!doctype html><html><head><meta charset="utf-8"><title>rackscape — home-lab switch catalog</title>',
            '<style>body{font-family:-apple-system,"Segoe UI",Roboto,Arial,sans-serif;background:#f2f4f7;margin:0}',
            'header{background:#12233b;color:#fff;padding:26px 40px}header h1{margin:0;font-size:22px}',
            'header p{margin:6px 0 0;color:#9db4d0;font-size:13px}',
            'main{max-width:1500px;margin:0 auto;padding:28px 40px 70px;display:grid;gap:18px;',
            'grid-template-columns:repeat(auto-fill,minmax(460px,1fr))}',
            '.c{background:#fff;border:1px solid #dde3ea;border-radius:10px;padding:12px 14px}',
            '.c h3{margin:2px 0 8px;font-size:14px}.c img{width:100%;display:block;background:#fff}',
            'code{background:#eef1f5;padding:1px 5px;border-radius:4px;font-size:12px}</style></head><body>',
            '<header><h1>rackscape — home-lab switch catalog</h1><p>Layout-only faceplates of popular home-lab switches, '
            'all drawn from JSON specs by the same engine. Layouts approximated from product photos; not affiliated with '
            'any vendor. Specs live in <code>examples/homelab/</code>.</p></header><main>']
    showcase = [f for f in sorted(glob(os.path.join(ROOT, 'examples', 'vlan-*.json')))]
    for f in showcase:
        s = json.load(open(f))
        spath = render(s, os.path.join(ROOT, 'docs', 'img', s['name'] + '.svg'))
        sw, sh = map(lambda v: int(float(v)),
                     _re2.search(r'width="([0-9.]+)" height="([0-9.]+)"', open(spath).read(400)).groups())
        subprocess.run(['google-chrome', '--headless', '--disable-gpu', '--hide-scrollbars',
                        '--force-device-scale-factor=1.6', f'--window-size={sw},{sh}',
                        f'--screenshot={spath[:-4]}.png', 'file://' + spath], capture_output=True)
        os.remove(spath)
        cards.append((s['name'], s['title']))

    for mid, name in cards:
        html.append(f'<div class="c"><h3>{name}</h3><img src="img/{mid}.png" loading="lazy" alt="{name}"></div>')
    html.append('<div class="c" style="grid-column:1/-1"><h3>The max_angle knob — same panel at 45°, 60° and 70° '
                '(default is now 80, even tighter than the bottom row)</h3>'
                '<img src="angle-comparison.png" loading="lazy" alt="max_angle comparison"></div>')
    html.append('</main></body></html>')
    open(os.path.join(ROOT, 'docs', 'index.html'), 'w').write('\n'.join(html))
    print('catalog:', len(cards), 'models -> docs/index.html')

if __name__ == '__main__':
    main()
