"""CLI: python -m rackscape examples/*.json  ->  face-<name>.svg (+ PNG if Chrome present)."""
import argparse, glob, json, os, shutil, sys
from .render import SpecError, render, to_png, validate


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rackscape", description='Render faceplate spec JSON files to SVG.')
    ap.add_argument('specs', nargs='*', help='spec JSON files (default: specs/*.json)')
    ap.add_argument('--out-dir', default='.', help='directory for output SVG/PNG')
    ap.add_argument('--png', action='store_true', help='also rasterize with headless Chrome')
    ap.add_argument('--check', action='store_true', help='validate specs only; print problems, render nothing')
    a = ap.parse_args(argv)
    files = a.specs or sorted(glob.glob(os.path.join('specs', '*.json')))
    if not files:
        print('no specs given and no specs/*.json found', file=sys.stderr)
        return 2
    bad = 0
    for f in files:
        base = os.path.splitext(os.path.basename(f))[0]
        try:
            spec = json.load(open(f))
        except json.JSONDecodeError as e:
            print(f'{f}: invalid JSON — line {e.lineno} column {e.colno}: {e.msg}', file=sys.stderr)
            bad += 1
            continue
        except OSError as e:
            print(f'{f}: cannot read — {e.strerror}', file=sys.stderr)
            bad += 1
            continue
        errs = validate(spec)
        if errs:
            print(f'{f}: {len(errs)} problem(s)', file=sys.stderr)
            for e in errs:
                print('  - ' + e, file=sys.stderr)
            bad += 1
            continue
        if a.check:
            print(f'{f}: OK')
            continue
        os.makedirs(a.out_dir, exist_ok=True)
        out = os.path.join(a.out_dir, f'face-{base}.svg')
        render(spec, out)
        print('wrote', out)
        if a.png:
            if shutil.which('google-chrome') or shutil.which('chromium'):
                to_png(out[:-4])
            else:
                print('  (no chrome found; skipped PNG)', file=sys.stderr)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
