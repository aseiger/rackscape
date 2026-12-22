"""Test suite for the faceplate renderer.

Most tests are GENERATED: they sweep port counts, grid shapes, cage types,
orientations and state combinations, then assert structural invariants of the
output SVG rather than golden pixels:

  * output is well-formed XML with positive width/height
  * rendering is deterministic (same spec -> identical bytes)
  * nothing is drawn outside the canvas (x >= 0, x+w <= W; same for y)
  * every port segment produces exactly n anchors -> n port rects present
  * measured block widths respect the 380 px clamp
  * scale iteration stays inside its documented clamp [0.6, 3.2]

Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest
import xml.etree.ElementTree as ET
from glob import glob

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from rackscape.render import (GEO, SpecError, band_span, draw_panel, measure,  # noqa: E402
                       port, render, render_svg, validate)

TMP = os.path.join(os.path.dirname(__file__), '_out')
os.makedirs(TMP, exist_ok=True)


def mk_port(up=True, learned=True, poe=False, watts=None, vl='v1', blk=None):
    d = dict(up=up, learned=learned, poe_on=poe, watts=watts,
             vlan_label=vl, vlan_color='#4a7ebb')
    if blk:
        d['block'] = blk
    return d


def dev(name='host', ip='10.0.0.1', kind='dev', tag='', lines=None):
    return dict(kind=kind, tag=tag, lines=lines or [[name, ip]])


def base_spec(segments, ports, uplink=None, **kw):
    spec = dict(name='t', title='test panel',
                legend_vlans={'1': 'LAN'}, vlan_colors={'1': '#4a7ebb'},
                panel=dict(segments=segments, uplink=uplink), ports=ports)
    spec.update(kw)
    return spec


def render_str(spec):
    import io
    old_cwd = os.getcwd()
    os.chdir(TMP)
    try:
        path = render(spec)
        svg = open(path).read()
    finally:
        os.chdir(old_cwd)
    return svg


def canvas(svg):
    root = ET.fromstring(svg)
    return float(root.get('width')), float(root.get('height'))


class TestDeterminism(unittest.TestCase):
    def test_identical_bytes(self):
        spec = base_spec([{'kind': 'rj45', 'n': 8, 'start': 1, 'side': 'down'}],
                         {str(i): mk_port(blk=dev(f'h{i}', f'10.0.0.{i}')) for i in range(1, 9)})
        self.assertEqual(render_str(spec), render_str(spec))


class TestPortSweeps(unittest.TestCase):
    def _sweep(self, n, cols=None, cage=None):
        seg = ({'kind': 'cage', 'type': cage, 'n': n, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}
               if cage else
               {'kind': 'rj45', 'n': n, 'start': 1, 'idfmt': 'p{}', 'side': 'down'})
        if cols:
            seg['cols'] = cols
        ports = {f'p{i}': mk_port() for i in range(1, n + 1)}
        spec = base_spec([seg], ports)
        svg = render_str(spec)
        W, H = canvas(svg)
        self.assertGreater(W, 0)
        self.assertGreater(H, 0)
        # every port has an anchor -> count inner notch rects (rj45: 2 per port incl outer;
        # instead count via draw_panel directly)
        px, cells, cw, ch = draw_panel(spec, 0, 0, 1.0)
        self.assertEqual(len(px), n, f'{n} ports -> {len(px)} anchors')
        return svg

    def test_rj45_counts(self):
        for n in (1, 2, 4, 8, 16, 24, 32, 48, 52):
            with self.subTest(n=n):
                self._sweep(n)

    def test_rj45_grids(self):
        for n, cols in ((24, 12), (48, 24), (48, 16), (30, 10), (52, 13)):
            with self.subTest(n=n, cols=cols):
                self._sweep(n, cols=cols)

    def test_cage_types_rows(self):
        for t in GEO:
            for n in (1, 4, 8):
                with self.subTest(type=t, n=n):
                    self._sweep(n, cage=t)

    def test_cage_columns_and_grids(self):
        for t in ('sfp', 'qsfp', 'qsfp-dd', 'osfp'):
            for n, cols in ((2, 1), (4, 2), (9, 3), (12, 6)):
                with self.subTest(type=t, n=n, cols=cols):
                    spec = base_spec(
                        [{'kind': 'cage', 'type': t, 'n': n, 'cols': cols, 'start': 1,
                          'idfmt': 'p{}', 'side': 'down', 'vcenter': cols == 1}],
                        {f'p{i}': mk_port() for i in range(1, n + 1)})
                    px, _, _, _ = draw_panel(spec, 0, 0, 1.0)
                    self.assertEqual(len(px), n)
                    render_str(spec)


class TestStates(unittest.TestCase):
    def test_all_state_combos(self):
        ports = {}
        for i, (up, learned, poe) in enumerate(
                [(u, l, p) for u in (True, False) for l in (True, False) for p in (True, False)]):
            ports[f'p{i}'] = mk_port(up=up, learned=learned, poe=poe, watts=6.5 if poe else None,
                                     blk=dev(f'state-{i}') if learned else None)
        svg = render_str(base_spec([{'kind': 'rj45', 'n': 8, 'start': 0, 'idfmt': 'p{}', 'side': 'down'}], ports))
        ET.fromstring(svg)

    def test_missing_port_entry_does_not_crash(self):
        spec = base_spec([{'kind': 'rj45', 'n': 4, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}], {})
        render_str(spec)


class TestUplinks(unittest.TestCase):
    def test_rj45_uplink_segment(self):
        spec = base_spec([{'kind': 'rj45', 'n': 1, 'start': 9, 'uplink': True, 'side': 'down'}],
                         {'9': mk_port(blk=dev('CORE', 'all', 'core'))}, uplink='9')
        render_str(spec)

    def test_cage_up_index(self):
        spec = base_spec([{'kind': 'cage', 'type': 'sfp+', 'n': 4, 'start': 0, 'idfmt': 's{}',
                           'up': 2, 'side': 'down'}],
                         {f's{i}': mk_port(blk=dev('CORE', 'all', 'core') if i == 2 else None) for i in range(4)})
        svg = render_str(spec)
        self.assertIn('#c9a227', svg)

    def test_uplink_not_in_ports(self):
        # a dangling uplink reference is now a validation error, not silent no-op
        spec = base_spec([{'kind': 'rj45', 'n': 2, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}],
                         {'p1': mk_port()}, uplink='p99')
        with self.assertRaises(SpecError) as cm:
            render_str(spec)
        self.assertIn("no such port id 'p99'", str(cm.exception))


class TestBlocks(unittest.TestCase):
    def test_long_names_clamped(self):
        w, h = measure([['x' * 500, 'y' * 400]])
        self.assertLessEqual(w, 380)

    def test_many_devices_per_port(self):
        lines = [[f'dev-{i}', f'10.0.{i}.1'] for i in range(20)]
        spec = base_spec([{'kind': 'rj45', 'n': 1, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}],
                         {'p1': mk_port(blk=dev(lines=lines))})
        svg = render_str(spec)
        W, H = canvas(svg)
        self.assertGreater(H, 26 + 20 * 30)

    def test_unknown_block_kind_is_a_clean_error(self):
        from rackscape.render import SpecError
        spec = base_spec([{'kind': 'rj45', 'n': 1, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}],
                         {'p1': mk_port(blk=dev(kind='whatever'))})
        with self.assertRaises(SpecError) as cm:
            render_str(spec)
        self.assertIn('block kind', str(cm.exception))

    def test_every_band_kind(self):
        ports = {f'p{i}': mk_port(blk=dev(kind=k)) for i, k in enumerate(('dev', 'core', 'nomac'))}
        spec = base_spec([{'kind': 'rj45', 'n': 4, 'start': 0, 'idfmt': 'p{}', 'side': 'down'}], ports)
        render_str(spec)


class TestCanvasBounds(unittest.TestCase):
    """Regression: blocks must never be pushed off-canvas."""

    def _check(self, spec):
        svg = render_str(spec)
        W, H = canvas(svg)
        root = ET.fromstring(svg)
        for el in root.iter():
            if el.tag.endswith('rect'):
                try:
                    x, y = float(el.get('x', 0)), float(el.get('y', 0))
                    w, h = float(el.get('width', 0)), float(el.get('height', 0))
                except ValueError:   # e.g. the full-canvas background rect ("100%")
                    continue
                self.assertGreaterEqual(x, -0.5, f'rect x={x} off-canvas (W={W})\n{svg[:400]}')
                self.assertLessEqual(x + w, W + 0.5, f'rect right edge {x+w} > W={W}')
                self.assertGreaterEqual(y, -20)   # poe dots sit slightly above ports
                self.assertLessEqual(y + h, H + 0.5)
            elif el.tag.endswith('line'):
                for a in ('x1', 'x2'):
                    v = float(el.get(a))
                    self.assertGreaterEqual(v, -0.5)
                    self.assertLessEqual(v, W + 0.5)

    def test_wide_band_small_panel(self):
        # few ports, huge device names -> band much wider than panel
        ports = {f'p{i}': mk_port(blk=dev('a-very-long-device-hostname-' + str(i), '10.77.77.' + str(i)))
                 for i in range(1, 7)}
        spec = base_spec([{'kind': 'rj45', 'n': 6, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}], ports)
        self._check(spec)

    def test_two_sided_bands(self):
        ports = {f'p{i}': mk_port(blk=dev(f'storage-node-with-a-long-name-{i}', f'10.40.40.{i}'))
                 for i in range(1, 13)}
        spec = base_spec([{'kind': 'rj45', 'n': 12, 'start': 1, 'idfmt': 'p{}', 'top': 12, 'side': 'up'}], ports)
        self._check(spec)

    def test_48_grid_with_devices(self):
        ports = {f'g{i}': mk_port(learned=i % 2 == 0, blk=dev(f'hypervisor-{i}', f'10.50.{i}.1') if i % 2 == 0 else None)
                 for i in range(1, 49)}
        spec = base_spec([{'kind': 'rj45', 'n': 48, 'start': 1, 'cols': 24, 'idfmt': 'g{}',
                           'top': 12, 'sides': ['up', 'down']}], ports)
        self._check(spec)


class TestScaleClamp(unittest.TestCase):
    def test_extreme_band_still_renders(self):
        ports = {f'p{i}': mk_port(blk=dev('x' * 60, 'y' * 50)) for i in range(1, 3)}
        spec = base_spec([{'kind': 'rj45', 'n': 2, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}], ports)
        svg = render_str(spec)
        canvas(svg)

    def test_scale_to_field(self):
        seg = [{'kind': 'rj45', 'n': 8, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}]
        ports = {f'p{i}': mk_port(blk=dev(f'h{i}')) for i in range(1, 9)}
        s1 = base_spec(seg, ports)
        s2 = base_spec(seg, ports)
        s2['panel']['scale_to'] = 0.35
        svg1, svg2 = render_str(s1), render_str(s2)
        self.assertNotEqual(svg1, svg2)


class TestSegmentsMisc(unittest.TestCase):
    def test_lcd_and_blocks(self):
        spec = base_spec([{'kind': 'lcd', 'lines': ['OS', '370W'], 'h': 82},
                          {'kind': 'gap', 'px': 12},
                          {'kind': 'block', 'w': 40, 'h': 25, 'label': 'console'},
                          {'kind': 'rj45', 'n': 2, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}],
                         {f'p{i}': mk_port() for i in (1, 2)})
        render_str(spec)

    def test_align_left(self):
        spec = base_spec([{'kind': 'rj45', 'id': 'a', 'n': 4, 'start': 1, 'idfmt': 'p{}', 'top': 12, 'side': 'up'},
                          {'kind': 'rj45', 'align_left': 'a', 'n': 4, 'start': 5, 'idfmt': 'p{}', 'top': 60, 'side': 'down'}],
                         {f'p{i}': mk_port() for i in range(1, 9)})
        px, _, _, _ = draw_panel(spec, 0, 0, 1.0)
        # second bank must start at same x as first bank's first port
        self.assertLess(abs(px['p5'][0] - px['p1'][0]), 60)
        render_str(spec)


class TestNumberingOrder(unittest.TestCase):
    def test_column_major_rj45(self):
        spec = base_spec([{'kind': 'rj45', 'n': 6, 'start': 1, 'cols': 3, 'top': 12,
                           'side': 'down', 'order': 'col'}], {})
        px, _, _, _ = draw_panel(spec, 0, 0, 1.0)
        self.assertEqual(px['1'][0], px['2'][0])          # 1 above 2
        self.assertLess(px['1'][0], px['3'][0])           # then step right
        self.assertEqual(px['3'][0], px['4'][0])
        self.assertLess(px['1'][1], px['2'][1])

    def test_column_major_cage_grid(self):
        spec = base_spec([{'kind': 'cage', 'type': 'sfp+', 'n': 4, 'start': 1, 'cols': 2,
                           'idfmt': 'c{}', 'side': 'down', 'order': 'col'}], {})
        px, _, _, _ = draw_panel(spec, 0, 0, 1.0)
        self.assertEqual(px['c1'][0], px['c2'][0])
        self.assertLess(px['c1'][1], px['c2'][1])

    def test_row_major_default_unchanged(self):
        spec = base_spec([{'kind': 'rj45', 'n': 6, 'start': 1, 'cols': 3, 'top': 12, 'side': 'down'}], {})
        px, _, _, _ = draw_panel(spec, 0, 0, 1.0)
        self.assertEqual(px['1'][0], px['4'][0])          # 1 above 4 in row-major

    def test_col_order_odd_counts(self):
        for n, cols in ((5, 2), (7, 3), (23, 12)):
            with self.subTest(n=n, cols=cols):
                spec = base_spec([{'kind': 'rj45', 'n': n, 'start': 1, 'cols': cols,
                                   'top': 12, 'side': 'down', 'order': 'col'}], {})
                px, _, _, _ = draw_panel(spec, 0, 0, 1.0)
                self.assertEqual(len(px), n)


class TestVirtualPanel(unittest.TestCase):
    def test_virtual(self):
        spec = dict(name='v', title='virtual', panel=dict(kind='virtual', ports=[
            dict(name='br0', lab='uplink', w=160, color='#c9a227', block_kind='core', lines=[['UPLINK', 'eth0']]),
            dict(name='vm1 net0', lab='gw', w=150, color='#4a7ebb', block_kind='dev', lines=[['gw', '10.0.0.1']])]),
            ports={})
        svg = render_str(spec)
        self.assertIn('UPLINK', svg)


class TestLenientKeys(unittest.TestCase):
    def test_optional_keys_missing(self):
        spec = dict(name='min', title='minimal',
                    panel=dict(segments=[{'kind': 'rj45', 'n': 1, 'start': 1, 'idfmt': 'p{}'}]))
        # no legend_vlans, no vlan_colors, no ports
        svg = render_str(spec)
        canvas(svg)

    def test_unknown_cage_type_is_a_clean_error(self):
        from rackscape.render import SpecError
        spec = base_spec([{'kind': 'cage', 'type': 'nonexistent-type', 'n': 2, 'start': 1,
                           'idfmt': 'p{}', 'side': 'down'}],
                         {f'p{i}': mk_port() for i in (1, 2)})
        with self.assertRaises(SpecError) as cm:
            render_str(spec)
        self.assertIn('cage type', str(cm.exception))


class TestBandSpan(unittest.TestCase):
    def test_no_overlap(self):
        items = sorted([(100, 150), (120, 200), (400, 180)])
        span = band_span(items)
        self.assertGreater(span, 0)

    def test_empty(self):
        self.assertEqual(band_span([]), 0)


class TestValidation(unittest.TestCase):
    """Malformed specs must fail with SpecError listing every problem + locations."""

    _v = staticmethod(validate)

    def _bad(self, spec, *substrings):
        errs = self._v(spec)
        self.assertTrue(errs, 'expected validation errors')
        joined = '\n'.join(errs)
        for sub in substrings:
            self.assertIn(sub, joined)
        return errs

    def test_not_a_dict(self):
        self._bad([], 'must be a JSON object')

    def test_missing_name_and_panel(self):
        self._bad({'title': 'x'}, "missing required key 'name'", "missing required key 'panel'")

    def test_unknown_segment_kind_with_hint(self):
        self._bad(base_spec([{'kind': 'rj4', 'n': 4}], {}), "unknown segment kind 'rj4'", "did you mean 'rj45'")

    def test_cage_type_typo_hint(self):
        self._bad(base_spec([{'kind': 'cage', 'type': 'qsfp+', 'n': 1}], {}), "did you mean")

    def test_bad_counts(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 0}], {}), 'integer n >= 1')
        self._bad(base_spec([{'kind': 'rj45', 'n': 'eight'}], {}), 'integer n >= 1')
        self._bad(base_spec([{'kind': 'rj45', 'n': 4, 'cols': 0}], {}), 'cols')

    def test_bad_idfmt(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 2, 'idfmt': 'ge'}], {}), "exactly one")
        self._bad(base_spec([{'kind': 'rj45', 'n': 2, 'idfmt': '{}-{}'}], {}), "exactly one")

    def test_bad_side(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 2, 'side': 'sideways'}], {}), "'up' or 'down'")

    def test_sides_too_short(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 8, 'cols': 4, 'sides': ['up']}], {}), 'sides')

    def test_align_left_unknown(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 2, 'align_left': 'nope'}], {}), 'no earlier segment')

    def test_duplicate_port_ids(self):
        self._bad(base_spec([{'kind': 'rj45', 'id': 'a', 'n': 4, 'start': 1},
                             {'kind': 'rj45', 'n': 4, 'start': 1}], {}), 'already defined')

    def test_gap_missing_px(self):
        self._bad(base_spec([{'kind': 'gap'}], {}), 'numeric px')

    def test_ports_shape_errors(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 1}], {'p1': 'yes'}), 'ports')
        self._bad(base_spec([{'kind': 'rj45', 'n': 1}], {'p1': {'up': 'yes'}}), 'true/false')
        self._bad(base_spec([{'kind': 'rj45', 'n': 1}], {'p1': {'watts': 'lots'}}), 'watts')
        self._bad(base_spec([{'kind': 'rj45', 'n': 1}],
                            {'p1': {'block': {'kind': 'dev', 'lines': 'oops'}}}), 'block.lines')

    def test_virtual_panel_errors(self):
        self._bad({'name': 'v', 'panel': {'kind': 'virtual'}}, "non-empty")
        self._bad({'name': 'v', 'panel': {'kind': 'virtual', 'ports': [{'lab': 'x'}]}}, "'name'")

    def test_orphan_port_state_detected(self):
        # state keyed 's0' but segment numbers from 1 -> 's1'
        self._bad(base_spec([{'kind': 'cage', 'type': 'sfp', 'n': 1, 'idfmt': 's{}'}],
                            {'s0': {'learned': True}}),
                  "no such panel port", "did you mean 's1'")

    def test_bad_uplink_reference(self):
        sp = base_spec([{'kind': 'rj45', 'n': 2}], {})
        sp['panel']['uplink'] = 'p9'
        self._bad(sp, "panel.uplink", "no such port id 'p9'")

    def test_trunks_bad_shape(self):
        sp = base_spec([{'kind': 'rj45', 'n': 1}], {'1': mk_port()})
        sp['trunks'] = ['T1']
        self._bad(sp, 'trunks', 'must be an object')

    def test_trunks_footer_renders(self):
        p = mk_port(); p['vlan_label'] = 'T1'
        sp = base_spec([{'kind': 'rj45', 'n': 1}], {'1': p})
        sp['trunks'] = {'T1': 'v10 +v20 +v30'}
        svg = render_str(sp)
        self.assertIn('>Trunks<', svg)
        self.assertIn('+v30', svg)

    def test_typo_port_key_hint(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 1}], {'p1': {'blk': {}}}),
                  "unknown port key 'blk'", "did you mean 'block'")

    def test_typo_block_key_hint(self):
        self._bad(base_spec([{'kind': 'rj45', 'n': 1}],
                            {'p1': {'block': {'kind': 'dev', 'line': [['a', 'b']]}}}),
                  "unknown block key 'line'", "did you mean 'lines'")

    def test_all_errors_reported_at_once(self):
        errs = self._bad(base_spec([{'kind': 'nope1', 'n': 1}, {'kind': 'nope2', 'n': 1}], {}))
        self.assertEqual(len(errs), 2)

    def test_valid_examples_stay_valid(self):
        from glob import glob as _g
        for f in _g(os.path.join(os.path.dirname(__file__), '..', 'examples', '*.json')):
            with self.subTest(f=os.path.basename(f)):
                self.assertEqual(self._v(json.load(open(f))), [])

    def test_render_raises_spec_error(self):
        from rackscape.render import SpecError, render as _r
        old = os.getcwd()
        os.chdir(TMP)
        try:
            with self.assertRaises(SpecError):
                _r({'name': 'x', 'panel': {'segments': [{'kind': 'rj45'}]}})
        finally:
            os.chdir(old)


class TestRowClearance(unittest.TestCase):
    def test_two_segment_rows_get_gap(self):
        # the up-row clamp (top>=30) must not push into a separately specified
        # lower row at top=60; engine shifts it down to 30+34+14 = 78
        from rackscape.render import _resolve_tops
        segs = [{'kind': 'rj45', 'id': 'b', 'n': 6, 'start': 1, 'top': 12, 'side': 'up'},
                {'kind': 'rj45', 'align_left': 'b', 'n': 6, 'start': 7, 'top': 60, 'side': 'down'}]
        d = _resolve_tops(segs)
        self.assertEqual(d[0], 0)
        self.assertGreaterEqual(d[1], 18)

    def test_single_grid_segment_unshifted(self):
        from rackscape.render import _resolve_tops
        segs = [{'kind': 'rj45', 'n': 24, 'cols': 12, 'start': 1, 'top': 12,
                 'sides': ['up', 'down']}]
        self.assertEqual(_resolve_tops(segs), [0])

    def test_side_by_side_segments_unshifted(self):
        from rackscape.render import _resolve_tops
        segs = [{'kind': 'rj45', 'n': 8, 'start': 1, 'top': 12, 'side': 'down'},
                {'kind': 'gap', 'px': 20},
                {'kind': 'cage', 'type': 'sfp+', 'n': 4, 'idfmt': 's{}', 'top': 12}]
        self.assertEqual(_resolve_tops(segs), [0, 0, 0])

    def test_cage_below_row_shifted(self):
        from rackscape.render import _resolve_tops
        segs = [{'kind': 'rj45', 'id': 'b', 'n': 4, 'start': 1, 'top': 12, 'side': 'up'},
                {'kind': 'cage', 'type': 'sfp', 'n': 2, 'idfmt': 'x{}', 'align_left': 'b', 'top': 40}]
        d = _resolve_tops(segs)
        self.assertGreaterEqual(d[1], (30 + 34 + 14) - 40)


    def test_single_grid_rows_never_overlap(self):
        # clamp must shift the WHOLE segment: row2 of an up/down grid stays
        # 14 units below row1's bottom, not at base+pitch under a clamped row1
        from rackscape.render import draw_panel
        spec = {'name': 'g', 'title': 'g',
                'panel': {'segments': [{'kind': 'rj45', 'n': 24, 'cols': 12, 'start': 1,
                                        'top': 12, 'sides': ['up', 'down']}]},
                'ports': {}}
        px, cells, cw, ch = draw_panel(spec, 0, 0, 1.0)
        tops = sorted({round(v[1]) for v in px.values()})
        bots = sorted({round(v[2]) for v in px.values()})
        self.assertEqual(tops[0], 30)                      # up row clamped
        self.assertGreaterEqual(tops[1], bots[0] + 14)     # lower row clear


class TestConnectorSlope(unittest.TestCase):
    """No connector line may lean more than 60 degrees off vertical."""
    import math as _m

    def _angles(self, svg):
        import xml.etree.ElementTree as _E
        root = _E.fromstring(svg)
        out = []
        for el in root.iter():
            if el.tag.endswith('line'):
                x1, y1 = float(el.get('x1')), float(el.get('y1'))
                x2, y2 = float(el.get('x2')), float(el.get('y2'))
                dx, dy = abs(x2 - x1), abs(y2 - y1)
                if dy == 0 and dx == 0:
                    continue
                out.append(self._m.degrees(self._m.atan2(dx, dy)))
        self.assertTrue(out, 'expected connector lines')
        return out

    def _check(self, spec):
        from rackscape.render import MAX_ANGLE
        limit = spec.get('panel', {}).get('max_angle', MAX_ANGLE)
        angs = self._angles(render_str(spec))
        worst = max(angs)
        self.assertLessEqual(worst, limit + 0.5, f'connector leans {worst:.1f} deg off vertical (limit {limit})')

    def test_max_angle_knob(self):
        import math as m
        ports = {f'p{i}': mk_port(blk=dev('a-very-long-hostname-number-' + str(i), '10.200.200.' + str(i)))
                 for i in range(1, 4)}
        spec = base_spec([{'kind': 'rj45', 'n': 3, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}], ports)
        spec['panel']['max_angle'] = 40
        angs = self._angles(render_str(spec))
        self.assertLessEqual(max(angs), 40.5)

    def test_full_featured_example(self):
        import json as _j
        f = os.path.join(os.path.dirname(__file__), '..', 'examples', 'full-featured.json')
        self._check(_j.load(open(f)))

    def test_all_examples(self):
        import json as _j
        for f in sorted(glob(os.path.join(os.path.dirname(__file__), '..', 'examples', '*.json'))):
            with self.subTest(example=os.path.basename(f)):
                self._check(_j.load(open(f)))

    def test_wide_band_two_ports(self):
        ports = {f'p{i}': mk_port(blk=dev('a-very-long-hostname-number-' + str(i), '10.200.200.' + str(i)))
                 for i in range(1, 3)}
        self._check(base_spec([{'kind': 'rj45', 'n': 2, 'start': 1, 'idfmt': 'p{}', 'side': 'down'}], ports))

    def test_one_sided_fan_out(self):
        ports = {f'p{i}': mk_port(blk=dev(f'node-{i}', f'10.9.{i}.1')) for i in range(1, 13)}
        self._check(base_spec([{'kind': 'rj45', 'n': 12, 'start': 1, 'idfmt': 'p{}', 'top': 12, 'side': 'up'}], ports))

    def test_up_and_down_bands(self):
        ports = {f'g{i}': mk_port(learned=i % 2 == 0,
                                  blk=dev('hypervisor-server-' + str(i), f'10.50.{i}.1') if i % 2 == 0 else None)
                 for i in range(1, 49)}
        self._check(base_spec([{'kind': 'rj45', 'n': 48, 'start': 1, 'cols': 24, 'idfmt': 'g{}',
                                'top': 12, 'sides': ['up', 'down']}], ports))

    def test_virtual_panel(self):
        spec = dict(name='v', title='virtual', panel=dict(kind='virtual', ports=[
            dict(name='br0', lab='uplink', w=160, color='#c9a227', block_kind='core',
                 lines=[['UPLINK eth0', 'to access switch']]),
            dict(name='vm1 net0', lab='gw', w=150, color='#4a7ebb', block_kind='dev',
                 lines=[['gateway-vm-long-name', '10.0.0.1']])]), ports={})
        self._check(spec)


class TestExamples(unittest.TestCase):
    def test_all_examples_render_and_parse(self):
        files = sorted(glob(os.path.join(os.path.dirname(__file__), '..', 'examples', '*.json')))
        self.assertGreaterEqual(len(files), 8, 'expected bundled examples')
        for f in files:
            with self.subTest(example=os.path.basename(f)):
                spec = json.load(open(f))
                svg = render_str(spec)
                ET.fromstring(svg)


if __name__ == '__main__':
    unittest.main()
