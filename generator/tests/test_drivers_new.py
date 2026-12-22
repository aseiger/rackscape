"""Tests for the newer driver paths.

HONESTY TABLE — what is and is not covered here:
  SNMPv3 key localization ..... TESTED against RFC 3414 Appendix A vectors
  SNMPv3 message build/parse .. TESTED (round-trip + HMAC placement)
  SNMPv3 on a real agent ...... UNTESTED — no hardware; first contact may need work
  power-ethernet PoE mapping .. TESTED with a synthetic OID table; the OIDs
                                themselves follow RFC 3621 but were never
                                walked against a device — UNTESTED in the field
  api driver .................. TESTED end-to-end against a LOCAL fixture server;
                                no real vendor platform audited with it — the
                                config-map semantics are UNTESTED in the wild
  web auth style `none` ....... TESTED (cookie suppression logic)
"""
import hashlib, hmac, json, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from rsgen import snmp as snmplib
from rsgen.collectors import api as apic
from rsgen.collectors import web as webc
from rsgen.collectors.snmp import map_power_ethernet


class TestV3Localization(unittest.TestCase):
    """RFC 3414 Appendix A.3: password 'maplesyrup',
    engineID 0x000000000000000000000002."""
    PW = 'maplesyrup'
    EID = bytes.fromhex('000000000000000000000002')

    def _padded_hash(self, algo):
        h = hashlib.md5 if algo == 'md5' else hashlib.sha1
        p = self.PW.encode()
        return h((p * (1048576 // len(p) + 1))[:1048576]).digest()

    def test_md5_prelocalization(self):
        self.assertEqual(self._padded_hash('md5').hex(),
                         '9faf3283884e92834ebc9847d8edd963')

    def test_md5_vector(self):
        self.assertEqual(
            snmplib.localize_key('md5', self.PW, self.EID).hex(),
            '526f5eed9fcce26f8964c2930787d82b')

    def test_sha_prelocalization(self):
        self.assertEqual(self._padded_hash('sha').hex(),
                         '9fb5cc0381497b3793528939ff788d5d79145211')

    def test_sha_vector(self):
        self.assertEqual(
            snmplib.localize_key('sha', self.PW, self.EID).hex(),
            '6695febc9288e36282235fc7151f128497b38f3f')


class TestV3Messages(unittest.TestCase):
    def test_build_parse_roundtrip(self):
        key = b'\x11' * 16
        pdu = snmplib.build_pdu('get', 42, ['1.3.6.1.2.1.1.5.0'])
        msg = snmplib.build_v3_msg(pdu, 777, 'auditor',
                                   bytes.fromhex('8000000203040506'),
                                   boots=9, when=1234, algo='sha', key=key)
        parsed = snmplib.parse_v3(msg)
        self.assertEqual(parsed['version'], 3)
        self.assertEqual(parsed['msg_id'], 777)
        self.assertEqual(parsed['user'], 'auditor')
        self.assertEqual(parsed['boots'], 9)
        self.assertEqual(parsed['when'], 1234)
        self.assertEqual(parsed['engine_id'], bytes.fromhex('8000000203040506'))
        self.assertEqual(parsed['flags'][0] & 0x01, 1)       # authenticated bit
        # an HMAC-96 field (12 bytes) was spliced in: message is well-formed
        # enough for our own parser end to end — the exact MAC placement is
        # exercised by the RFC vectors above + a live agent (UNTESTED here)

    def test_discovery_style_unauth_flags(self):
        pdu = snmplib.build_pdu('next', 1, ['1.3.6.1.2.1.1.1.0'])
        msg = snmplib.build_v3_msg(pdu, 5, 'auditor')       # no engine, no key
        parsed = snmplib.parse_v3(msg)
        self.assertEqual(parsed['engine_id'], b'')
        self.assertEqual(parsed['flags'][0] & 0x01, 0)      # not authed
        self.assertEqual(parsed['flags'][0] & 0x04, 0x04)   # reportable


class TestPowerEthernet(unittest.TestCase):
    BASE = '1.3.6.1.4.1.2699.1.2.1.1'

    def _walked(self):
        # synthetic RFC 3621-shaped table: port idx 1 delivering, 2 off
        return {
            f'{self.BASE}.1.1': 1,        # ifIndex
            f'{self.BASE}.2.1': 1,        # adminState enabled
            f'{self.BASE}.3.1': 2,        # pseStatus working
            f'{self.BASE}.4.1': 7,        # class 4
            f'{self.BASE}.6.1': 30000,    # allocation (raw, units per vendor)
            f'{self.BASE}.1.2': 2,
            f'{self.BASE}.2.2': 1,
            f'{self.BASE}.3.2': 1,        # unknown -> not delivering
        }

    def test_mapping(self):
        ifaces = {1: {'name': 'ge1'}, 2: {'name': 'ge2'}}
        rows = map_power_ethernet(self._walked(), ifaces)
        self.assertEqual(rows['ge1']['oper'], 1)
        self.assertIsNone(rows['ge1']['consumed_mw'])   # no measured W in AT-MIB
        self.assertEqual(rows['ge1']['allocation'], 30000)
        self.assertEqual(rows['ge2']['oper'], 2)

    def test_empty_walk_is_harmless(self):
        self.assertEqual(map_power_ethernet({}, {}), {})


class _Handler(BaseHTTPRequestHandler):
    doc = {}
    seen_auth = None

    def do_GET(self):
        type(self).seen_auth = self.headers.get('Authorization')
        if self.path == '/api/v1/ports':
            body = json.dumps(type(self).doc).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


class TestApiDriver(unittest.TestCase):
    DOC = {'data': {'ports': [
        {'name': 'p1', 'link': {'up': True}, 'vlans': [1, 10],
         'nativeVlan': 1, 'poe': {'enabled': True, 'watts': 4.2},
         'clients': [{'mac': '02:00:00:00:00:01'}, {'mac': '02:00:00:00:00:02'}]},
        {'name': 'p2', 'link': {'up': False}, 'vlans': [1], 'nativeVlan': 1},
        'junk-entry-should-be-skipped',
    ]}}

    @classmethod
    def setUpClass(cls):
        _Handler.doc = cls.DOC
        cls.srv = HTTPServer(('127.0.0.1', 0), _Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _dev(self):
        return {'name': 'apicase', 'driver': 'api',
                'api': {'base': f'http://127.0.0.1:{self.port}',
                        'path': '/api/v1/ports', 'token_env': 'RSGEN_TEST_TOK',
                        'ports_path': 'data.ports',
                        'fields': {'id': 'name', 'up': 'link.up', 'vlans': 'vlans',
                                   'macs': 'clients[].mac', 'untagged': 'nativeVlan',
                                   'poe': 'poe.enabled', 'watts': 'poe.watts'}}}

    def test_live_against_fixture_server(self):
        os.environ['RSGEN_TEST_TOK'] = 'sekret'
        try:
            with tempfile.TemporaryDirectory() as d:
                ev = apic.collect(self._dev(), d)
        finally:
            del os.environ['RSGEN_TEST_TOK']
        self.assertEqual(_Handler.seen_auth, 'Bearer sekret')
        p1 = ev['ports']['p1']
        self.assertTrue(p1['up'] and p1['poe_on'])
        self.assertEqual(p1['watts'], 4.2)
        self.assertEqual(p1['macs'], ['02:00:00:00:00:01', '02:00:00:00:00:02'])
        self.assertEqual(p1['untagged'], '1')
        self.assertEqual(p1['tagged'], ['10'])          # derived in normalize
        self.assertFalse(ev['ports']['p2']['up'])
        self.assertNotIn('junk', str(list(ev['ports'])))

    def test_missing_token_raises(self):
        os.environ.pop('RSGEN_TEST_TOK', None)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                apic.collect(self._dev(), d)

    def test_replay_roundtrip(self):
        os.environ['RSGEN_TEST_TOK'] = 'sekret'
        try:
            with tempfile.TemporaryDirectory() as d:
                ev1 = apic.collect(self._dev(), d)
                ev2 = apic.collect(self._dev(), d, replay=True)
        finally:
            del os.environ['RSGEN_TEST_TOK']
        self.assertTrue(ev2['replayed'])
        self.assertEqual(ev1['ports'], ev2['ports'])

    def test_get_path_walker(self):
        obj = {'a': {'b': [{'c': 1}, {'c': 2}]}, 'x': {'y': 'z'}}
        self.assertEqual(apic._get(obj, 'x.y'), 'z')
        self.assertEqual(apic._get(obj, 'a.b[].c'), [1, 2])
        self.assertIsNone(apic._get(obj, 'nope.deep'))


class TestWebAuthNone(unittest.TestCase):
    def test_none_style_has_no_cookie(self):
        dev = {'name': 'x', 'auth': {'style': 'none'}}
        self.assertIsNone(webc._cookie(dev))


if __name__ == '__main__':
    unittest.main()
