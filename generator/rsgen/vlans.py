"""VLAN naming/colouring and the port vlan_label text convention.

vlan_label format (shared with the renderer, purely cosmetic): untagged first
as `vN`, then tagged as `+vN +vM`. Uplinks carry 'all'.
"""


class Vlans:
    def __init__(self, names=None, colors=None, uplink_color='#8a6d1a', empty_color='#667'):
        # inventory keys may be JSON strings; normalize to int
        self.names = {int(k): v for k, v in (names or {}).items()}
        self.colors = {int(k): v for k, v in (colors or {}).items()}
        self.uplink_color = uplink_color
        self.empty_color = empty_color

    def label(self, untagged=None, tagged=(), uplink=False):
        if uplink:
            return 'all', self.uplink_color
        tg = sorted({str(t) for t in tagged}, key=lambda v: int(v) if str(v).isdigit() else 0)
        un = None if untagged in (None, '') else str(untagged)
        if not un and not tg:
            return '', self.empty_color
        txt = (f'v{un}' if un else '') + (' ' if un and tg else '') + ' '.join(f'+v{t}' for t in tg)
        col = self.colors.get(int(un), self.empty_color) if un and not tg else '#556'
        return txt, col

    def legend(self):
        """legend_vlans / vlan_colors blocks for the spec (string keys, sorted)."""
        legend = {str(v): self.names[v] for v in sorted(self.names)}
        colors = {str(v): self.colors[v] for v in sorted(self.colors)}
        return legend, colors
