"""Virtual panel EXAMPLE for the python driver.

Renders a host's bridge as a faceplate: uplink port + one port per member
guest, colored by VLAN. All content comes from the inventory device entry —
this file shows the plugin contract, it is not a specific person's network.

Plugin contract: define build(ctx) -> rackscape spec dict, where ctx has:
  device   the inventory device entry
  inv      the whole inventory (ctx['inv']['_dir'] = inventory's directory)
  naming   rsgen.naming.Naming — mac<->name/ip lookups from hosts_file
  vlans    rsgen.vlans.Vlans — names/colors + label() helper
  raw_dir  where evidence/raw dumps live
  evidence(name) -> loaded evidence dict for a physical device
  captured  the resolved capture stamp
"""


def build(ctx):
    d = ctx['device']
    vlans = ctx['vlans']
    ports = [dict(name=d.get('uplink_name', 'br0'), lab='uplink', w=170, gap=28,
                  color='#c9a227', block_kind='core',
                  lines=[['core L2 segment', d.get('uplink_note', 'trunk')],
                         ['all VLANs', 'tagged']])]
    for i, m in enumerate(d.get('members', [])):
        v = m.get('vlan')
        col = vlans.colors.get(int(v), '#5b7fae') if v else '#5b7fae'
        lab = f'v{v}' if v else ''
        ports.append(dict(name=m['name'], lab=lab, w=150,
                          gap=28 if i == len(d.get('members', [])) - 1 else 10,
                          color=col, block_kind='dev',
                          lines=[[m['name'], ', '.join(m.get('ips', []))],
                                 [lab, m.get('note', '')]]))
    legend, colors = vlans.legend()
    spec = {'name': d['name'], 'title': d.get('title', d['name']),
            'captured': ctx['captured']}
    if legend:
        spec['legend_vlans'] = legend
    if colors:
        spec['vlan_colors'] = colors
    spec['panel'] = {'kind': 'virtual', 'ports': ports}
    spec['ports'] = {}
    return spec
