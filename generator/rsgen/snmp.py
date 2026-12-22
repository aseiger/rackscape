#!/usr/bin/env python3
"""Minimal dependency-free SNMPv2c client (GET/GETNEXT/GETBULK walk) + BER codec.
Enough for deterministic network audits: sysDescr, ifTable/ifName, Q-BRIDGE-MIB FDB, LLDP-MIB."""
import socket, struct

# ---------- BER encode ----------
def _len(n):
    if n < 128: return bytes([n])
    b = n.to_bytes((n.bit_length()+7)//8, 'big')
    return bytes([0x80 | len(b)]) + b

def _tlv(tag, val): return bytes([tag]) + _len(len(val)) + val

def enc_oid(oid):
    parts = [int(x) for x in oid.strip('.').split('.')]
    out = bytearray([40*parts[0] + parts[1]])
    for p in parts[2:]:
        if p < 128: out.append(p)
        else:
            b = []
            while p: b.insert(0, p & 0x7f); p >>= 7
            for i in range(len(b)-1): b[i] |= 0x80
            out.extend(b)
    return bytes(out)

def _intbytes(v):
    if v == 0: return b'\x00'
    n = (v.bit_length() + 8) // 8
    return v.to_bytes(n, 'big', signed=True)

def build_msg(community, pdu_type, reqid, oids, max_reps=50):
    vbl = _build_vbl(oids)
    if pdu_type == 0xa5:  # GETBULK
        pdu_body = (_tlv(0x02, _intbytes(reqid)) + _tlv(0x02, b'\x00')
                    + _tlv(0x02, _intbytes(max_reps)) + _tlv(0x30, vbl))
    else:                 # GET / GETNEXT
        pdu_body = (_tlv(0x02, _intbytes(reqid)) + _tlv(0x02, b'\x00')
                    + _tlv(0x02, b'\x00') + _tlv(0x30, vbl))
    pdu = _tlv(pdu_type, pdu_body)
    msg = _tlv(0x02, b'\x01') + _tlv(0x04, community.encode()) + pdu  # v2c = 1
    return _tlv(0x30, msg)

def _build_vbl(oids):
    vbl = b''
    for o in oids:
        vbl += _tlv(0x30, _tlv(0x06, enc_oid(o)) + _tlv(0x05, b''))  # SEQUENCE { OID, NULL }
    return vbl

def build_pdu(mode, reqid, oids, max_reps=50):
    pdu = {'get': 0xa0, 'next': 0xa1, 'bulk': 0xa5}[mode]
    vbl = _build_vbl(oids)
    if pdu == 0xa5:
        body = (_tlv(0x02, _intbytes(reqid)) + _tlv(0x02, b'\x00')
                + _tlv(0x02, _intbytes(max_reps)) + _tlv(0x30, vbl))
    else:
        body = (_tlv(0x02, _intbytes(reqid)) + _tlv(0x02, b'\x00')
                + _tlv(0x02, b'\x00') + _tlv(0x30, vbl))
    return _tlv(pdu, body)

# ---------- BER decode ----------
def _read(buf, i):
    tag = buf[i]; i += 1
    if tag == 0x9f:                      # high-tag-number form (e.g. relative OID 0x9F85)
        tag = (tag << 8) | buf[i]; i += 1
    l = buf[i]; i += 1
    if l & 0x80:
        n = l & 0x7f; l = int.from_bytes(buf[i:i+n], 'big'); i += n
    return tag, buf[i:i+l], i + l

def dec_oid(b):
    first = b[0]; parts = [first // 40, first % 40]
    v = 0
    for byte in b[1:]:
        v = (v << 7) | (byte & 0x7f)
        if not byte & 0x80: parts.append(v); v = 0
    return '.'.join(map(str, parts))

def parse_response(data):
    """returns list of (oid, value) from a v1/v2c response PDU; raises on error status"""
    _, msg, _ = _read(data, 0)
    _, reqid, i = _read(msg, 0)          # version
    _, comm, i = _read(msg, i)           # community
    ptype, pdu, _ = _read(msg, i)
    return _pdu_out(ptype, pdu)

def _pdu_out(ptype, pdu):
    """decode a request PDU (shared by v2c and v3 scopedPDUs)"""
    _, reqid_b, j = _read(pdu, 0)           # request-id
    _, status_b, j = _read(pdu, j)
    status = int.from_bytes(status_b, 'big') if status_b else 0
    _, nr, j = _read(pdu, j)                # error-index
    _, vbl, _ = _read(pdu, j)
    out = []
    k = 0
    while k < len(vbl):
        t0, vben, k = _read(vbl, k)          # varbind = SEQUENCE { OID, value }
        t1, obv, j2 = _read(vben, 0)
        oid = dec_oid(obv)
        t2, val, _ = _read(vben, j2)
        if t2 == 0x02: v = int.from_bytes(val, 'big', signed=True)
        elif t2 == 0x04:
            try:
                s = val.decode('ascii')
                v = s if all(32 <= ord(c) < 127 for c in s) else ':'.join(f'{b:02x}' for b in val)
            except Exception:
                v = ':'.join(f'{b:02x}' for b in val)
        elif t2 == 0x06: v = dec_oid(val)
        elif t2 == 0x43: v = int.from_bytes(val, 'big')          # counter32
        elif t2 == 0x41: v = int.from_bytes(val, 'big')          # counter64
        elif t2 == 0x42: v = int.from_bytes(val, 'big')          # gauge32
        elif t2 == 0x44: v = val.hex(':')                        # octet string (binary)
        elif t2 == 0x05: v = None                                # null (endOfMib uses 0x82)
        else: v = val.hex()
        out.append((oid, v))
    if ptype == 0xa8:  # Report (bad community / unknown user in v3)
        raise RuntimeError(f'SNMP report (bad community?) from response')
    if status: raise RuntimeError(f'SNMP error status {status}')
    return out

def snmp(host, community, oids, mode='get', port=161, timeout=2.5, retries=1, max_reps=50):
    reqid = 1234567
    pdu = {'get': 0xa0, 'next': 0xa1, 'bulk': 0xa5}[mode]
    pkt = build_msg(community, pdu, reqid, oids, max_reps)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(timeout)
    for _ in range(retries + 1):
        try:
            s.sendto(pkt, (host, port))
            data, _ = s.recvfrom(65535)
            return parse_response(data)
        except socket.timeout:
            continue
    s.close()
    raise TimeoutError(f'no SNMP response from {host} (community rejected or filtered)')

def walk(host, community, base, mode='next', max_rows=8000):
    """walk subtree; returns dict oid->value (oids relative to base omitted entries dropped)"""
    results = {}
    cur = [base]
    while len(results) < max_rows:
        if mode == 'bulk':
            oids = [cur[0]] if len(cur) == 1 else cur
            resp = snmp(host, community, oids, 'bulk')
        else:
            resp = snmp(host, community, cur[:1], 'next')
        nxt = None
        advanced = False
        for oid, val in resp:
            if not oid.startswith(base + '.') and oid != base:
                return results
            if val is None and oid == base:
                pass
            results[oid] = val
            nxt = oid; advanced = True
        if not nxt or nxt == cur[0]:
            return results
        cur = [nxt]
    return results

# ================= SNMPv3 (USM) — authNoPriv and noAuthNoPriv =================
#
# ⚠ UNTESTED AGAINST HARDWARE: written to RFC 3414/3826 from the spec; the
# key-localization logic is verified against the RFC 3414 Appendix A test
# vectors and message build/parse round-trips are unit-tested, but this code
# has never exchanged a packet with a real v3 agent. Expect to debug on first
# contact (engineID formats, time windows). PRIV (encryption) is NOT
# implemented — AES needs primitives outside the standard library; devices
# configured privRequired will reject us.
import hmac, hashlib

def localize_key(algo, password, engine_id):
    """RFC 3414 §5: K = H(password cycled to 1 MB); the localized key is
    H(K + engineID + K). Full digest length: 16 bytes MD5, 20 bytes SHA
    (HMAC-96 truncates on use, not here)."""
    p = password.encode()
    k = (p * (1048576 // len(p) + 1))[:1048576]
    h = hashlib.md5 if algo == 'md5' else hashlib.sha1
    key = h(k).digest()
    return h(key + engine_id + key).digest()


def _usm_secparams(engine_id, boots, when, user, auth_param=b''):
    """returns (DER bytes, absolute-offset-of-auth-param-inside-these-bytes)"""
    e = (_tlv(0x04, engine_id) + _tlv(0x02, _intbytes(boots))
         + _tlv(0x02, _intbytes(when)) + _tlv(0x04, user.encode()))
    ap_tlv = _tlv(0x04, auth_param)
    body = e + ap_tlv
    return _tlv(0x30, body), len(e) + 2        # 2 = tag+len of the OCTET STRING


def build_v3_msg(pdu_bytes, msg_id, user, engine_id=b'', boots=0, when=0,
                 algo=None, key=None):
    """assemble a full v3 message; when algo+key given, HMAC-SHA-96/MD5-96
    authentication is applied over the zeroed-authParameter field (RFC 3414 §7)."""
    authed = bool(algo and key)
    flags = 0x01 if authed else 0x04          # auth | reportable
    scoped = _tlv(0x30, _tlv(0x04, engine_id) + _tlv(0x04, b'') + pdu_bytes)
    sp, ap_off = _usm_secparams(engine_id, boots, when, user,
                                b'\x00' * 12 if authed else b'')
    head = (_tlv(0x02, b'\x03') + _tlv(0x02, _intbytes(msg_id))
            + _tlv(0x02, _intbytes(65507)) + _tlv(0x04, bytes([flags]))
            + _tlv(0x02, b'\x03'))            # securityModel = USM
    sec_oct = _tlv(0x04, sp)
    msg = bytearray(_tlv(0x30, head + sec_oct + scoped))
    if authed:
        off = 2 + len(head) + 2 + 2 + ap_off  # seq hdr + head + oct-hdr + seq-hdr
        h = (hashlib.md5 if algo == 'md5' else hashlib.sha1)
        mac = hmac.new(key, bytes(msg), h).digest()[:12]
        msg[off:off + 12] = mac
    return bytes(msg)


def parse_v3(data):
    """parse a v3 message -> dict(version, flags, engine_id, boots, when,
    user, pdu_type, vars). Raises on BER or PDU error status."""
    _, msg, _ = _read(data, 0)
    i = 0
    _, ver, i = _read(msg, i)
    _, msg_id, i = _read(msg, i)
    _, max_sz, i = _read(msg, i)
    _, flags, i = _read(msg, i)
    _, sec_model, i = _read(msg, i)
    _, sp_octets, i = _read(msg, i)
    _, sp, _ = _read(sp_octets, 0)          # unwrap the USM SEQUENCE
    j = 0
    _, engid, j = _read(sp, j)
    _, boots_b, j = _read(sp, j)
    _, when_b, j = _read(sp, j)
    _, user, j = _read(sp, j)
    _, scoped, i = _read(msg, i)
    k = 0
    _, sctx_eng, k = _read(scoped, k)
    _, ctx_name, k = _read(scoped, k)
    ptype, pdu, _ = _read(scoped, k)
    out = {'version': int.from_bytes(ver, 'big') if ver else 0,
           'msg_id': int.from_bytes(msg_id, 'big') if msg_id else 0,
           'flags': flags, 'engine_id': engid or sctx_eng,
           'boots': int.from_bytes(boots_b, 'big') if boots_b else 0,
           'when': int.from_bytes(when_b, 'big') if when_b else 0,
           'user': user.decode('utf-8', 'replace'),
           'pdu_type': ptype}
    out['vars'] = _pdu_out(ptype, pdu)
    return out


class V3:
    """stateful v3 session: discovers the authoritative engineID once (report
    exchange), then signs every request. UNTESTED against real agents."""

    def __init__(self, host, user, algo='sha', password=None,
                 port=161, timeout=2.5):
        self.host, self.user = host, user
        self.algo, self.password = algo, password
        self.port, self.timeout = port, timeout
        self.engine_id, self.boots, self.when = b'', 0, 0
        self._key = None
        self._msg_id = 1000
        self.discovered = False

    def _send(self, pkt):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(self.timeout)
        try:
            s.sendto(pkt, (self.host, self.port))
            data, _ = s.recvfrom(65535)
            return data
        finally:
            s.close()

    def _request(self, pdu_bytes):
        if not self.discovered:
            self._discover()
        self._msg_id += 1
        pkt = build_v3_msg(pdu_bytes, self._msg_id, self.user,
                           self.engine_id, self.boots, self.when,
                           self.algo if self._key else None, self._key)
        resp = parse_v3(self._send(pkt))
        if resp['pdu_type'] == 0x85:                 # report: re-sync once
            self.engine_id = resp['engine_id'] or self.engine_id
            self.boots, self.when = resp['boots'], resp['when']
            if self._key:
                self._msg_id += 1
                pkt = build_v3_msg(pdu_bytes, self._msg_id, self.user,
                                   self.engine_id, self.boots, self.when,
                                   self.algo, self._key)
                resp = parse_v3(self._send(pkt))
            if resp['pdu_type'] == 0x85:
                raise RuntimeError(
                    f'SNMPv3 report from {self.host}: '
                    + ', '.join(str(v) for _, v in resp['vars']))
        elif self._key and not (resp['flags'] and resp['flags'][0] & 0x01):
            raise RuntimeError(f'SNMPv3 response from {self.host} is not '
                               'authenticated — agent ignored our auth')
        return resp

    def _discover(self):
        self._msg_id += 1
        # a real (tiny) GETNEXT of sysDescr is friendlier than an empty PDU:
        pkt = build_v3_msg(build_pdu('next', self._msg_id,
                                     ['1.3.6.1.2.1.1.1.0']),
                           self._msg_id, self.user)
        resp = parse_v3(self._send(pkt))
        if not resp['engine_id']:
            raise RuntimeError(f'SNMPv3 discovery got no engineID from {self.host}')
        self.engine_id = resp['engine_id']
        self.boots, self.when = resp['boots'], resp['when']
        if self.password:
            self._key = localize_key(self.algo, self.password, self.engine_id)
        self.discovered = True

    def get(self, oids):
        return self._request(build_pdu('get', 0, oids))['vars']

    def next(self, oids):
        return self._request(build_pdu('next', 0, oids))['vars']

    def walk(self, base, max_rows=8000):
        results, cur = {}, [base]
        while len(results) < max_rows:
            resp = self.next(cur[:1])
            nxt = None
            for oid, val in resp:
                if not oid.startswith(base + '.') and oid != base:
                    return results
                results[oid] = val
                nxt = oid
            if not nxt or nxt == cur[0]:
                return results
            cur = [nxt]
        return results


if __name__ == '__main__':
    import sys
    host, comm = sys.argv[1], sys.argv[2]
    print(snmp(host, comm, ['1.3.6.1.2.1.1.1.0','1.3.6.1.2.1.1.5.0']))
