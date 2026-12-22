"""rsgen CLI: collect -> build -> check.

  python3 -m rsgen collect [name ...]   # talk to devices (needs network + creds)
  python3 -m rsgen build   [name ...]   # evidence -> specs/ (offline, deterministic)
  python3 -m rsgen check   [spec.json]  # validate specs against the rackscape engine
  python3 -m rsgen manifest             # sha256 of raw/ for diff-verifiable re-audits

Options: --inventory inventory.json (default ./inventory.json), --raw, --out.
The renderer is found via $RACKSCAPE_HOME (default ~/rackscape) or on sys.path.
"""
import argparse, os, sys

from .inventory import load_inventory, InventoryError, resolve
from .collectors import get_driver
from .evidence import save_evidence, manifest as make_manifest
from .spec import build_all


def _devices(inv, names):
    out = []
    for d in inv['devices']:
        if names and d['name'] not in names:
            continue
        if d.get('enable') is False:
            continue
        out.append(d)
    if names:
        known = {d['name'] for d in inv['devices']}
        for n in names:
            if n not in known:
                raise SystemExit(f'no such device in inventory: {n}')
    return out


def cmd_collect(inv, args):
    raw_dir = resolve(None, inv, 'raw_dir', 'raw')
    for d in _devices(inv, args.names):
        if d['driver'] == 'python':
            print(f'skip {d["name"]}: python driver has no collector')
            continue
        print(f'collect {d["name"]} via {d["driver"]} ({d.get("ip")}) ...')
        ev = get_driver(d['driver'])(d, raw_dir, replay=args.replay)
        path = save_evidence(ev, raw_dir)
        errs = ev.get('collect_errors') or {}
        print(f'  -> {path}: {len(ev["ports"])} ports'
              + (f', WARN pages failed: {", ".join(errs)}' if errs else ''))


def cmd_build(inv, args):
    raw_dir = resolve(None, inv, 'raw_dir', 'raw')
    out_dir = args.out or resolve(None, inv, 'out_dir', 'specs')
    for path, nports, nv in build_all(inv, raw_dir, out_dir, args.names or None):
        print(f'spec: {path} ({nports} physical ports, {nv} virtual)')


def _load_validate():
    """import rackscape.render.validate from sys.path, $RACKSCAPE_HOME,
    or the parent directory (when this folder lives inside a rackscape checkout)."""
    def _try():
        try:
            from rackscape.render import validate
            return validate
        except ImportError:
            return None
    v = _try()
    if v:
        return v
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for home in (os.environ.get('RACKSCAPE_HOME', ''),
                 os.path.expanduser('~/rackscape'), os.path.dirname(here)):
        if home and os.path.isdir(home):
            sys.path.insert(0, home)
            v = _try()
            if v:
                return v
            sys.path.remove(home)
    raise SystemExit('cannot import rackscape.render '
                     '(set $RACKSCAPE_HOME or run from a rackscape checkout)')


def cmd_check(inv, args):
    validate = _load_validate()
    out_dir = args.out or resolve(None, inv, 'out_dir', 'specs') if inv else 'specs'
    files = args.specs or sorted(
        os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.endswith('.json'))
    import json
    bad = 0
    for path in files:
        try:
            spec = json.load(open(path))
        except Exception as e:
            print(f'{path}: unreadable: {e}')
            bad += 1
            continue
        errs = validate(spec)
        if errs:
            bad += 1
            print(f'{path}: {len(errs)} problem(s)')
            for e in errs:
                print(f'  - {e}')
        else:
            print(f'{path}: ok')
    return 1 if bad else 0


def cmd_manifest(inv, args):
    raw_dir = resolve(None, inv, 'raw_dir', 'raw') if inv else 'raw'
    text = make_manifest(raw_dir)
    out = os.path.join(os.path.dirname(raw_dir.rstrip('/')) or '.', 'raw.sha256')
    with open(out, 'w') as f:
        f.write(text)
    print(f'{out}: {len(text.splitlines())} files')


def main(argv=None):
    ap = argparse.ArgumentParser(prog='rsgen', description=__doc__.splitlines()[0])
    ap.add_argument('--inventory', default='inventory.json')
    ap.add_argument('--raw', help='override inventory raw_dir')
    ap.add_argument('--out', help='override inventory out_dir (build/check)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name, doc in [('collect', 'audit devices -> raw evidence'),
                      ('build', 'evidence -> rackscape specs'),
                      ('manifest', 'sha256 manifest of raw/')]:
        sp = sub.add_parser(name, help=doc)
        sp.add_argument('names', nargs='*')
        if name == 'collect':
            sp.add_argument('--replay', action='store_true',
                            help='re-parse saved raw dumps instead of talking to devices')
    cp = sub.add_parser('check', help='validate specs against the rackscape engine')
    cp.add_argument('specs', nargs='*')
    args = ap.parse_args(argv)

    inv = None
    if os.path.exists(args.inventory):
        try:
            inv = load_inventory(args.inventory)
        except InventoryError as e:
            raise SystemExit(str(e))
    elif args.cmd in ('collect', 'build'):
        raise SystemExit(f'no inventory at {args.inventory}')
    if inv and args.raw:
        inv['raw_dir'] = args.raw
    if inv and args.out:
        inv['out_dir'] = args.out

    if args.cmd == 'collect':
        cmd_collect(inv, args)
    elif args.cmd == 'build':
        cmd_build(inv, args)
    elif args.cmd == 'check':
        return cmd_check(inv, args)
    elif args.cmd == 'manifest':
        cmd_manifest(inv, args)
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)
