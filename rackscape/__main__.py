"""CLI: python -m rackscape examples/*.json  ->  face-<name>.svg (+ PNG if Chrome present)."""
import argparse, glob, json, os, shutil, sys
from .render import render, to_png


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rackscape", description='Render faceplate spec JSON files to SVG.')
    ap.add_argument('specs', nargs='*', help='spec JSON files (default: specs/*.json)')
    ap.add_argument('--out-dir', default='.', help='directory for output SVG/PNG')
    ap.add_argument('--png', action='store_true', help='also rasterize with headless Chrome')
    a = ap.parse_args(argv)
    files = a.specs or sorted(glob.glob(os.path.join('specs', '*.json')))
    if not files:
        print('no specs given and no specs/*.json found', file=sys.stderr)
        return 2
    for f in files:
        spec = json.load(open(f))
        base = os.path.splitext(os.path.basename(f))[0]
        os.makedirs(a.out_dir, exist_ok=True)
        out = os.path.join(a.out_dir, f'face-{base}.svg')
        render(spec, out)
        print('wrote', out)
        if a.png:
            if shutil.which('google-chrome') or shutil.which('chromium'):
                to_png(out[:-4])
            else:
                print('  (no chrome found; skipped PNG)', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
