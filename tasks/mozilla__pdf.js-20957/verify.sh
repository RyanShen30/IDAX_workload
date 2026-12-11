#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import json, re, sys
from pathlib import Path

results = Path('/run/idax-results')
def parse_jasmine(step_name):
    txt = next(results.glob(f'*/*/{step_name}.stdout')).read_text(errors='replace')
    m = re.search(r'(\d+)\s+specs?,\s+(\d+)\s+failures?(?:,\s+(\d+)\s+pending\s+specs?)?', txt)
    if not m:
        return None
    return {
        'specs': int(m.group(1)),
        'failures': int(m.group(2)),
        'pending': int(m.group(3)) if m.group(3) else 0,
    }

r1 = parse_jasmine('002')
r2 = parse_jasmine('004')
nm = Path('/testbed/node_modules')
pkg_dirs = sum(1 for p in nm.iterdir() if p.is_dir()) if nm.exists() else 0
assert pkg_dirs > 100, f'node_modules incomplete: {pkg_dirs}'
assert r1 and r1['specs'] > 1000 and r1['failures'] == 0, f'round1 failed: {r1}'
assert r2 and r2['specs'] > 1000 and r2['failures'] == 0, f'round2 failed: {r2}'
payload = {
    'task': 'mozilla__pdf.js-20957',
    'round1_unittestcli': r1,
    'round2_unittestcli': r2,
    'node_modules_top_dirs': pkg_dirs,
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
