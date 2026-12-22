"""Tests for the rackscape generator: parsers, evidence, specs, inventory.

Run from the generator/ folder:  python3 -m unittest discover -s tests -v
Pure standard library; all fixtures synthetic (fake MACs/names/addresses).
"""
import json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GEN = os.path.dirname(HERE)
sys.path.insert(0, GEN)
sys.path.insert(0, os.path.dirname(GEN))     # parent: the rackscape package

from rsgen.collectors import web as webc
from rsgen.evidence import normalize_ports, new_evidence, dump_evidence, manifest
from rsgen.naming import Naming
from rsgen.spec import (build_switch_spec, seg_port_ids, apply_trunk_tokens,
                        build_all)
from rsgen.vlans import Vlans
from rsgen.inventory import validate_inv

FIX = os.path.join(HERE, 'fixtures')


def fix(name):
    with open(os.path.join(FIX, name), encoding='utf-8', errors='replace') as f:
        return f.read()


class TestWebParsers(unittest.TestCase):
    def test_fwd_tbl(self):
        rows = webc.parse_fwd_tbl(fix('fwd.html'))
        self.assertIn(('02:00:00:00:00:01', '1', 'dynamic', '1'), rows)
        self.assertIn(('02:00:00:00:00:05', '99', 'static', '7'), rows)
        for mac, vlan, _t, port in rows:
            self.assertRegex(mac, r'^[0-9a-f]{2}(:[0-9a-f]{2}){5}$')
            self.assertTrue(vlan.isdigit() and port.isdigit())

    def test_stats(self):
        st = webc.parse_stats(fix('stats.html'))
        self.assertEqual(st['1'], 'Link Up')
        self.assertEqual(st['4'], 'Link Down')

    def test_pse(self):
        pse = webc.parse_pse(fix('pse.html'))
        self.assertEqual(pse['1'], {'poe': 'On', 'watts': 6.5})
        self.assertEqual(pse['2'], {'poe': 'Off', 'watts': None})

    def test_pvid(self):
        pv = webc.parse_pvid(fix('pvid.html'))
        self.assertEqual(pv['2'], '10')

    def test_replay_builds_evidence(self):
        dev = {'name': 'replay', 'driver': 'web', 'ip': '192.0.2.99',
               'auth': {'style': 'md5-cat', 'user': 'admin', 'password_env': 'X'},
               'replay_pages': {'fwd': os.path.join(FIX, 'fwd.html'),
                                'stats': os.path.join(FIX, 'stats.html'),
                                'pvid': os.path.join(FIX, 'pvid.html'),
                                'poe': os.path.join(FIX, 'pse.html')}}
        with tempfile.TemporaryDirectory() as d:
            ev = webc.collect(dev, d, replay=True)
        self.assertTrue(ev['replayed'])
        p1 = ev['ports']['1']
        self.assertTrue(p1['up'] and p1['learned'] and p1['poe_on'])
        self.assertEqual(p1['watts'], 6.5)
        self.assertEqual(p1['untagged'], '1')
        self.assertEqual(p1['tagged'], ['10'])          # derived: seen minus native
        self.assertEqual(ev['ports']['4']['up'], False)


class TestEvidence(unittest.TestCase):
    def test_normalize(self):
        ev = normalize_ports({'1': {'macs': ['AA:BB:CC:DD:EE:FF', 'aa:bb:cc:dd:ee:ff'],
                                    'vlans': ['30', '1', 1], 'untagged': 1}})
        self.assertEqual(ev['1']['macs'], ['aa:bb:cc:dd:ee:ff'])
        self.assertEqual(ev['1']['tagged'], ['30'])

    def test_dump_stable(self):
        a = new_evidence('x', 'snmp', {'1': {'up': True, 'macs': ['b:b'], 'vlans': ['2']}}, {})
        b = new_evidence('x', 'snmp', {'1': {'up': True, 'macs': ['b:b'], 'vlans': ['2']}}, {})
        a['collected'] = b['collected'] = '2026-01-01T00:00:00'
        self.assertEqual(dump_evidence(a), dump_evidence(b))

    def test_manifest_skips_cookies(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, 'a.txt'), 'w').write('x')
            open(os.path.join(d, 'b.cookies'), 'w').write('secret')
            m = manifest(d)
            self.assertIn('a.txt', m)
            self.assertNotIn('cookies', m)


class TestNaming(unittest.TestCase):
    def test_preference_and_matching(self):
        hosts = {'hosts': [
            {'ip': '198.51.100.1', 'mac': 'AA:BB:CC:00:00:01', 'rdns': '', 'ha': {'name': 'hare'}},
            {'ip': '198.51.100.2', 'mac': 'aa:bb:cc:00:00:01', 'rdns': 'rdnsname'},
            {'ip': '198.51.100.3', 'mac': 'aa:bb:cc:00:00:02', 'rdns': 'firewall-lan'},
        ]}
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
            json.dump(hosts, f)
            path = f.name
        nm = Naming.load(path)
        name, ips = nm.dev_line('aa:bb:cc:00:00:01')
        self.assertEqual(name, 'rdnsname')              # rdns beats ha
        self.assertEqual(sorted(ips.split(', ')), ['198.51.100.1', '198.51.100.2'])
        self.assertEqual(nm.ips_matching(lambda n: n.startswith('firewall')),
                         ['198.51.100.3'])
        os.unlink(path)


class TestSpecBuild(unittest.TestCase):
    DEVICE = {
        'name': 'sw1', 'title': 'test sw1', 'driver': 'snmp', 'uplink': '9',
        'segments': [
            {'kind': 'rj45', 'n': 8, 'start': 1, 'poe': True, 'side': 'down'},
            {'kind': 'gap', 'px': 30},
            {'kind': 'cage', 'type': 'sfp+', 'n': 1, 'start': 9, 'side': 'down'}],
    }
    EV = {
        'device': 'sw1', 'driver': 'snmp', 'collected': '2026-01-01T12:00:00',
        'sources': {}, 'ports': {
            '1': {'up': True, 'learned': True, 'poe_on': True, 'watts': 6.4,
                  'macs': ['aa:00:00:00:00:01'], 'vlans': ['1', '20'],
                  'untagged': '1', 'tagged': ['20'], 'flags': []},
            '2': {'up': True, 'learned': False, 'poe_on': False, 'watts': None,
                  'macs': [], 'vlans': [], 'untagged': None, 'tagged': [], 'flags': []},
            '3': {'up': False, 'learned': False, 'poe_on': False, 'watts': None,
                  'macs': [], 'vlans': [], 'untagged': None, 'tagged': [], 'flags': []},
            '4': {'up': True, 'learned': True, 'poe_on': False, 'watts': None,
                  'macs': ['aa:00:00:00:00:04'], 'vlans': ['1'],
                  'untagged': None, 'tagged': [], 'flags': ['bp-offset']},
            '9': {'up': True, 'learned': True, 'poe_on': False, 'watts': None,
                  'macs': ['aa:00:00:00:00:09'], 'vlans': ['1'],
                  'untagged': '1', 'tagged': [], 'flags': []},
        },
    }

    def _build(self, device=None):
        vlans = Vlans({'1': 'LAN', '20': 'WIFI'}, {'1': '#111111', '20': '#222222'})
        nm = Naming({'aa:00:00:00:00:01': {'name': 'dev-a', 'ips': {'198.51.100.5'},
                                           'names': {'dev-a'}}})
        return build_switch_spec(device or self.DEVICE, self.EV, vlans, nm, '2026-01-01')

    def test_port_ids(self):
        self.assertEqual(seg_port_ids(self.DEVICE['segments'][0]),
                         ['1', '2', '3', '4', '5', '6', '7', '8'])

    def test_blocks(self):
        spec = self._build()
        self.assertEqual(spec['ports']['1']['block']['kind'], 'dev')
        self.assertEqual(spec['ports']['1']['block']['lines'], [['dev-a', '198.51.100.5']])
        self.assertEqual(spec['ports']['2']['block']['kind'], 'nomac')
        self.assertNotIn('block', spec['ports']['3'])
        self.assertEqual(spec['ports']['9']['block']['kind'], 'core')

    def test_bp_offset_marker_without_acc_kind(self):
        blk = self._build()['ports']['4']['block']
        self.assertEqual(blk['kind'], 'dev')
        self.assertTrue(blk['tag'].startswith('bp-offset'))

    def test_only_known_block_kinds(self):
        kinds = {p['block']['kind'] for p in self._build()['ports'].values() if 'block' in p}
        self.assertTrue(kinds <= {'dev', 'core', 'nomac'})


class TestTrunkTokens(unittest.TestCase):
    def _spec(self, name, ports):
        return {'name': name, 'panel': {'segments': [
                    {'kind': 'rj45', 'n': len(ports), 'start': 1}]},
                'ports': ports}

    def test_threshold(self):
        dense = 'v1 +v20 +v30 +v500'          # 4 VLANs
        three = 'v1 +v20 +v30'                 # 3 VLANs, 12 chars -> inline
        s = self._spec('a', {'1': {'vlan_label': dense}, '2': {'vlan_label': three},
                             '3': {'vlan_label': 'all'}, '4': {'vlan_label': ''}})
        apply_trunk_tokens([s])
        self.assertEqual(s['ports']['1']['vlan_label'], 'T1')
        self.assertEqual(s['ports']['2']['vlan_label'], three)
        self.assertEqual(s['ports']['3']['vlan_label'], 'all')
        self.assertEqual(s['trunks'], {'T1': dense})

    def test_char_threshold_alone(self):
        long3 = 'v1 +v100 +v1000'              # 3 VLANs but > 14 chars
        s = self._spec('a', {'1': {'vlan_label': long3}})
        apply_trunk_tokens([s])
        self.assertEqual(s['ports']['1']['vlan_label'], 'T1')

    def test_global_within_build(self):
        x, y = 'v1 +v10 +v20 +v30', 'v1 +v40 +v50 +v60 +v70'
        a = self._spec('a', {'1': {'vlan_label': x}, '2': {'vlan_label': y}})
        b = self._spec('b', {'1': {'vlan_label': x}})         # same set, other panel
        apply_trunk_tokens([a, b])
        self.assertEqual(a['ports']['1']['vlan_label'], 'T1')
        self.assertEqual(a['ports']['2']['vlan_label'], 'T2')
        self.assertEqual(b['ports']['1']['vlan_label'], 'T1')  # global within build
        self.assertEqual(b['trunks'], {'T1': x})

    def test_deterministic(self):
        mk = lambda: [self._spec('a', {'2': {'vlan_label': 'v1 +v2 +v3 +v4'},
                                       '1': {'vlan_label': 'v5 +v6 +v7 +v8'}})]
        s1, s2 = mk(), mk()
        apply_trunk_tokens(s1)
        apply_trunk_tokens(s2)
        self.assertEqual(json.dumps(s1), json.dumps(s2))
        self.assertEqual(s1[0]['ports']['1']['vlan_label'], 'T1')  # port-id order


class TestInventory(unittest.TestCase):
    BASE = {'devices': [
        {'name': 'a', 'driver': 'snmp', 'ip': '192.0.2.1', 'community_env': 'X',
         'segments': [{'kind': 'rj45', 'n': 4, 'start': 1}]},
    ]}

    def test_valid(self):
        self.assertEqual(validate_inv(self.BASE), [])

    def test_problems_all_at_once(self):
        errs = validate_inv({'devices': [
            {'name': 'a', 'driver': 'telepathy'},
            {'name': 'a', 'driver': 'snmp'},
            {'name': 'b', 'driver': 'web', 'ip': '192.0.2.2', 'auth': {'style': 'basic'}}]})
        self.assertGreaterEqual(len(errs), 5)

    def test_shipped_example_is_valid(self):
        inv = json.load(open(os.path.join(GEN, 'inventory.example.json')))
        self.assertEqual(validate_inv(inv), [])


class TestEndToEndOffline(unittest.TestCase):
    """inventory + pre-authored evidence -> specs -> rackscape validate."""

    def _validate(self):
        try:
            from rackscape.render import validate
            return validate
        except ImportError:
            self.skipTest('rackscape package not importable')

    def test_pipeline(self):
        with tempfile.TemporaryDirectory() as d:
            raw = os.path.join(d, 'raw')
            os.makedirs(raw)
            ev = {'device': 'tor1', 'driver': 'snmp', 'collected': '2026-01-01T00:00:00',
                  'sources': {}, 'ports': {
                      'ge1': {'up': True, 'learned': True, 'poe_on': False, 'watts': None,
                              'macs': ['02:00:00:00:00:aa'], 'vlans': ['1', '10', '20', '99'],
                              'untagged': '1', 'tagged': ['10', '20', '99'], 'flags': []}},
                  'raw': {}}
            with open(os.path.join(raw, 'tor1.evidence.json'), 'w') as f:
                json.dump(ev, f)
            inv = {'captured': 'auto', 'devices': [{
                'name': 'tor1', 'driver': 'snmp', 'ip': '192.0.2.10',
                'community_env': 'X', 'uplink': 'ge9',
                'segments': [{'kind': 'rj45', 'n': 8, 'start': 1, 'idfmt': 'ge{}'},
                             {'kind': 'gap', 'px': 20},
                             {'kind': 'cage', 'type': 'sfp+', 'n': 1, 'start': 9,
                              'idfmt': 'ge{}'}]}]}
            written = build_all(inv, raw, os.path.join(d, 'specs'))
            spec = json.load(open(written[0][0]))
            # dense trunk (4 VLANs) became a token with a footer entry
            self.assertEqual(spec['ports']['ge1']['vlan_label'], 'T1')
            self.assertEqual(spec['trunks'], {'T1': 'v1 +v10 +v20 +v99'})
            self.assertEqual(self._validate()(spec), [])     # renderer accepts it


if __name__ == '__main__':
    unittest.main()
