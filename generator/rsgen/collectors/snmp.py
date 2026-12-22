"""SNMP driver: standard MIBs -> evidence; optional ArubaOS-MAS private add-on.

Walks system, ifTable/ifName, dot1dBasePort (with the linear-offset fallback
for ArubaOS 7.x which omits access ports of non-default VLANs), Q-BRIDGE-MIB
FDB, LLDP remote table, ipNetToMedia (ARP) and — when private_mibs ==
'aruba-mas' — the ArubaOS PoE + per-port PVID tables.

Raw dumps (<name>.snmp.json + .snmp.raw.txt) are written for the audit trail;
the evidence file keys ports by interface name (or ifindex with port_key).
"""
import json, os, datetime
from .. import snmp as snmplib   # rsgen/snmp.py: the SNMPv2c client
from ..evidence import new_evidence, save_raw

OPER = {1: 'up', 2: 'down', 3: 'testing'}


class _V2:
    """adapter so v2c and v3 sessions expose the same .walk/.get"""
    def __init__(self, host, comm):
        self.host, self.comm = host, comm
    def walk(self, base):
        return snmplib.walk(self.host, self.comm, base)
    def get(self, oids):
        return snmplib.snmp(self.host, self.comm, oids)


def _w(sess, raw_lines, base):
    d = sess.walk(base)
    for k in sorted(d, key=lambda o: [int(x) if x.isdigit() else x for x in o.split('.')]):
        raw_lines.append(f'{k} = {d[k]!r}')
    return d


def _idx(d):
    return {int(k.rsplit('.', 1)[1]): v for k, v in d.items() if k.rsplit('.', 1)[1].isdigit()}


def evidence_from(device, data):
    """Build the evidence dict from a collected data blob (live walk or replay)."""
    ifaces = {int(k): v for k, v in data.get('interfaces', {}).items()}
    fdb = data.get('fdb', {})
    poe = data.get('poe', {})
    pvid = data.get('pvid', {})
    fallback_bps = {int(k) for k in (data.get('bridge_port_fallback_linear') or {})}

    key_by = device.get('port_key', 'name')   # 'name' (default) or 'ifindex'
    ports = {}
    for i, st in ifaces.items():
        pid = str(i) if key_by == 'ifindex' else st['name']
        if pid is None:
            continue
        ports[pid] = {'up': st['oper'] == 'up', 'learned': False, 'poe_on': False,
                      'watts': None, 'macs': [], 'vlans': [], 'untagged': None,
                      'tagged': [], 'flags': []}
    for key, v in fdb.items():
        vlan, mac = key.split('|')
        pid = (str(v['ifindex']) if key_by == 'ifindex' else v['port_name'])
        p = ports.setdefault(pid, {'up': False, 'learned': False, 'poe_on': False,
                                   'watts': None, 'macs': [], 'vlans': [],
                                   'untagged': None, 'tagged': [], 'flags': []})
        p['macs'].append(mac)
        p['vlans'].append(str(vlan))
        p['learned'] = True
    for name, pe in poe.items():
        if name in ports:
            ports[name]['poe_on'] = bool(pe.get('oper') == 1)
            mw = pe.get('consumed_mw')
            ports[name]['watts'] = round(mw / 1000, 1) if mw else None
    for name, pv in pvid.items():
        if name in ports:
            ports[name]['untagged'] = str(pv)
    offset_ports = {v.get('port_name') for v in fdb.values()
                    if v.get('bridge_port') in fallback_bps}
    for name in offset_ports:
        if name in ports:
            ports[name]['flags'].append('bp-offset')

    sources = {'mac_table': '[snmp] Q-BRIDGE fdb', 'port_state': '[snmp] ifTable'}
    if poe:
        sources['poe'] = f"[snmp] {data.get('poe_source', 'aruba-mas')} poe"
    if pvid:
        sources['pvid'] = '[snmp] aruba-mas pvid'
    if fallback_bps:
        sources['bp_offset'] = '[snmp] linear bridge-port offset fill'

    return new_evidence(device['name'], 'snmp', ports, sources)


def map_power_ethernet(walked, ifaces):
    """AT-MIB / POWER-ETHERNET-MIB (RFC 3621) pethMainPsePortTable
    (base 1.3.6.1.4.1.2699.1.2.1.1) -> data['poe'] rows.

    ⚠ UNTESTED AGAINST HARDWARE: column meanings are per RFC 3621 —
      .1 pethMainPsePortIfIndex, .2 pseAdminState (enabled=1),
      .3 pseStatus (working=2), .4 class, .6 allocation.
    Treat first-contact results skeptically; some vendors ship private MIBs
    only. The standard table has NO measured consumption, so watts stay None
    (the renderer then draws the PoE dot without a number — honest).
    'allocation' is kept raw; its units are stated inconsistently across
    vendor docs and must not be presented as measured watts.
    """
    rows = {}
    for k, v in walked.items():
        parts = k.split('.')
        if len(parts) < 2 or not (parts[-2].isdigit() and parts[-1].isdigit()):
            continue
        rows.setdefault(parts[-1], {})[int(parts[-2])] = v
    out = {}
    for pidx, cols in sorted(rows.items(), key=lambda kv: int(kv[0])):
        ifi = cols.get(1) or int(pidx)
        try:
            ifi = int(ifi)
        except (TypeError, ValueError):
            continue
        name = ifaces.get(ifi, {}).get('name', f'poe-port-{pidx}')
        delivering = cols.get(2) == 1 and cols.get(3) == 2
        out[name] = {'admin': cols.get(2), 'oper': 1 if delivering else 2,
                     'class': cols.get(4), 'allocation': cols.get(6),
                     'consumed_mw': None}
    return out


def collect(device, raw_dir, replay=False):
    if replay:
        path = device.get('replay_raw') or os.path.join(raw_dir, f"{device['name']}.snmp.json")
        if not os.path.isabs(path):
            path = os.path.join(raw_dir, path)
        data = json.load(open(path))
        ev = evidence_from(device, data)
        ev['raw'] = {'snmp_json': path}
        ev['replayed'] = True
        return ev
    host = device['ip']
    if device.get('version') == 3:
        # ⚠ UNTESTED against real v3 agents (see rsgen/snmp.py banner)
        user = os.environ.get(device.get('user_env', ''), '') or device.get('user', '')
        if not user:
            raise RuntimeError(f"{device['name']}: no v3 user "
                               f"(set ${device.get('user_env')})")
        algo = device.get('auth_proto', 'sha')
        pw = os.environ.get(device.get('auth_key_env', ''), '')
        sess = snmplib.V3(host, user, algo=algo, password=pw or None)
        data_via = ('SNMPv3 authNoPriv' if pw else 'SNMPv3 noAuthNoPriv')
    else:
        comm = os.environ.get(device.get('community_env', ''), '') or device.get('community', '')
        if not comm:
            raise RuntimeError(f"{device['name']}: no community "
                               f"(set ${device.get('community_env')})")
        sess = _V2(host, comm)
        data_via = 'SNMPv2c'
    raw_lines = []
    data = {'host': host, 'collected_via': data_via, 'oids': {}}

    for oid, name in [('1.3.6.1.2.1.1.1.0', 'sysDescr'), ('1.3.6.1.2.1.1.3.0', 'sysUpTime'),
                      ('1.3.6.1.2.1.1.5.0', 'sysName'), ('1.3.6.1.2.1.1.6.0', 'sysLocation')]:
        try:
            data['oids'][name] = sess.get([oid])[0][1]
        except Exception as e:
            data['oids'][name] = f'ERR {e}'

    # interfaces
    ifDescr = _w(sess, raw_lines, '1.3.6.1.2.1.2.2.1.2')
    _w(sess, raw_lines, '1.3.6.1.2.1.2.2.1.3')
    _w(sess, raw_lines, '1.3.6.1.2.1.2.2.1.4')
    ifMac = _w(sess, raw_lines, '1.3.6.1.2.1.2.2.1.6')
    ifOper = _w(sess, raw_lines, '1.3.6.1.2.1.2.2.1.8')
    ifAdmin = _w(sess, raw_lines, '1.3.6.1.2.1.2.2.1.7')
    ifName = _w(sess, raw_lines, '1.3.6.1.2.1.31.1.1.1.1')
    ifAlias = _w(sess, raw_lines, '1.3.6.1.2.1.31.1.1.1.18')
    ifSpeedH = _w(sess, raw_lines, '1.3.6.1.2.1.31.1.1.1.15')
    I = {'descr': _idx(ifDescr), 'name': _idx(ifName), 'alias': _idx(ifAlias),
         'oper': _idx(ifOper), 'admin': _idx(ifAdmin), 'mac': _idx(ifMac), 'mbps': _idx(ifSpeedH)}
    ifaces = {}
    for i in sorted(set(I['descr']) | set(I['name'])):
        ifaces[i] = {'name': I['name'].get(i) or I['descr'].get(i),
                     'alias': I['alias'].get(i, ''),
                     'oper': OPER.get(I['oper'].get(i), str(I['oper'].get(i))),
                     'admin': {1: 'up', 2: 'down'}.get(I['admin'].get(i), str(I['admin'].get(i))),
                     'mac': I['mac'].get(i, ''), 'link_mbps': I['mbps'].get(i)}
    data['interfaces'] = ifaces

    # bridge port -> ifindex, with documented linear fallback (ArubaOS 7.x)
    baseport = {int(k.rsplit('.', 1)[1]): v for k, v in
                _w(sess, raw_lines, '1.3.6.1.2.1.17.1.4.1.2').items()}
    bp2if = dict(baseport)
    fdb_raw = _w(sess, raw_lines, '1.3.6.1.2.1.17.7.1.2.2.1.2')
    if baseport:
        offs = sorted(bp - i for bp, i in baseport.items())
        off = offs[len(offs) // 2]
        taken = set(baseport.values())
        for k, v in fdb_raw.items():
            bp = int(v)
            if bp not in bp2if and (bp - off) not in taken:
                guess = bp - off
                if guess in ifaces:
                    bp2if[bp] = guess
                    data.setdefault('bridge_port_fallback_linear', {})[str(bp)] = guess
    data['bridge_port_to_ifindex'] = bp2if
    fallback_bps = {int(k) for k in (data.get('bridge_port_fallback_linear') or {})}

    # Q-BRIDGE FDB: index = vlan + 6 mac octets
    fdb, offset_ports = {}, set()
    for k, v in fdb_raw.items():
        parts = k.split('.')
        if len(parts) < 20:
            continue
        vlan = int(parts[13])
        mac = ':'.join(f'{int(x):02x}' for x in parts[14:20])
        name = ifaces.get(bp2if.get(v), {}).get('name', '?')
        fdb[f'{vlan}|{mac}'] = {'bridge_port': v, 'ifindex': bp2if.get(v), 'port_name': name}
        if v in fallback_bps:
            offset_ports.add(name)
    data['fdb'] = fdb

    # LLDP remote table
    remDesc = _w(sess, raw_lines, '1.0.8802.1.1.2.1.4.1.1.7')
    remSys = _w(sess, raw_lines, '1.0.8802.1.1.2.1.4.1.1.9')
    remSysD = _w(sess, raw_lines, '1.0.8802.1.1.2.1.4.1.1.1')
    lldp = {}
    for k, v in remSys.items():
        parts = k.split('.')
        if len(parts) < 6:
            continue
        lldp[int(parts[-2])] = {'remote_system': v,
                                'remote_port_desc': remDesc.get(k, ''),
                                'remote_sys_descr': str(remSysD.get(k, ''))[:160]}
    data['lldp_neighbors_by_local_ifindex'] = lldp

    # ARP (ipNetToMedia)
    arp_tbl = {}
    for k, v in _w(sess, raw_lines, '1.3.6.1.2.1.4.22.1.2').items():
        parts = k.split('.')
        if len(parts) >= 15:
            arp_tbl['.'.join(parts[11:15])] = {'ifindex': int(parts[10]), 'mac': str(v)}
    data['arp'] = arp_tbl

    # optional vendor tables
    poe, pvid = {}, {}
    if device.get('poe_mibs') == 'power-ethernet':
        # ⚠ UNTESTED against hardware — see map_power_ethernet()
        poe.update(map_power_ethernet(_w(sess, raw_lines, '1.3.6.1.4.1.2699.1.2.1.1'), ifaces))
        data['poe_source'] = 'power-ethernet'
    if device.get('private_mibs') == 'aruba-mas':
        # ArubaOS-MAS PoE: 14823.2.2.1.18.1.1.1.<col>.<portidx>; observed S2500 7.4.1.12:
        # col 2=adminEnabled 3=oper(1=delivering) 12=mW consumed 13=mV 14=mA
        poe_cols = {}
        for k, v in _w(sess, raw_lines, '1.3.6.1.4.1.14823.2.2.1.18.1.1.1').items():
            parts = k.split('.')
            if len(parts) < 2 or not (parts[-2].isdigit() and parts[-1].isdigit()):
                continue
            poe_cols.setdefault(int(parts[-1]), {})[int(parts[-2])] = v
        for pidx, cols in sorted(poe_cols.items()):
            name = ifaces.get(pidx, {}).get('name', f'poe-port-{pidx}')
            poe[name] = {'admin': cols.get(2), 'oper': cols.get(3),
                         'consumed_mw': cols.get(12), 'voltage_mv': cols.get(13),
                         'current_ma': cols.get(14), 'max_mw': cols.get(10)}
        # per-port PVID: 14823.2.2.1.3.1.1.1.11.1.<ifindex>
        for k, v in _w(sess, raw_lines, '1.3.6.1.4.1.14823.2.2.1.3.1.1.1.11').items():
            parts = k.split('.')
            if len(parts) >= 2 and parts[-2] == '1' and parts[-1].isdigit():
                name = ifaces.get(int(parts[-1]), {}).get('name')
                if name:
                    pvid[name] = int(v)
        data['poe'] = poe
        data['pvid'] = pvid
        data['cpu_temp'] = _w(sess, raw_lines, '1.3.6.1.4.1.14823.2.2.1.2.1.10').get(
            '1.3.6.1.4.1.14823.2.2.1.2.1.10.0', '')

    j = save_raw(raw_dir, f"{device['name']}.snmp.json", json.dumps(data, indent=1))
    t = save_raw(raw_dir, f"{device['name']}.snmp.raw.txt", '\n'.join(raw_lines) + '\n')
    ev = evidence_from(device, data)
    ev['raw'] = {'snmp_json': j, 'snmp_raw': t}
    return ev
