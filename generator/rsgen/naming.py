"""mac -> human name + ips, from a hosts file.

hosts file format (same as the audit's hosts.json): {"hosts": [{"ip","mac",
"rdns","ha":{"name"},...}, ...]}. Name preference: rdns > HA name > 'unnamed'.
Missing file degrades gracefully — blocks then show MACs only.
"""
import json, os


class Naming:
    def __init__(self, by_mac=None, entries=None):
        self.by_mac = by_mac or {}
        # per-host-entry (display_name, ip) pairs — display name is rdns else HA
        # name; kept for builders that match hosts BY NAME across interfaces.
        self.entries = entries or []

    @classmethod
    def load(cls, path):
        nm = cls()
        if not path or not os.path.exists(path):
            return nm
        hosts = json.load(open(path)).get('hosts', [])
        order = []
        for h in hosts:
            m = (h.get('mac') or '').lower()
            if not m:
                continue
            if m not in nm.by_mac:
                nm.by_mac[m] = {'name': None, 'names': set(), 'ips': set(),
                                'rdns': [], 'ha': None}
                order.append(m)
            rec = nm.by_mac[m]
            rdns = h.get('rdns')
            ha = (h.get('ha') or {}).get('name')
            if rdns:
                rec['names'].add(rdns)
                rec['rdns'].append(rdns)
            if ha:
                rec['names'].add(ha)
                rec['ha'] = rec['ha'] or ha
            rec['ips'].add(h.get('ip'))
            self_disp = h.get('rdns') or (h.get('ha') or {}).get('name') or ''
            nm.entries.append((self_disp, h.get('ip')))
        for m in order:
            rec = nm.by_mac[m]
            # audit convention: first rDNS wins, else HA name, else unnamed
            rec['name'] = (rec['rdns'] or [None])[0] or rec['ha'] or 'unnamed'
            rec.pop('rdns')
            rec.pop('ha')
        return nm
        return nm

    def dev_line(self, mac):
        """[name, ips] pair for a spec block line."""
        d = self.by_mac.get(mac.lower())
        if not d:
            return ['unknown', mac.lower()]
        return [d['name'], ', '.join(sorted(i for i in d['ips'] if i))]

    def devs_for(self, macs):
        return [self.dev_line(m) for m in sorted(macs)]

    def ips_matching(self, fn):
        """sorted ips of host entries whose display name satisfies fn."""
        return sorted({ip for nm_name, ip in self.entries if fn(nm_name) and ip})
