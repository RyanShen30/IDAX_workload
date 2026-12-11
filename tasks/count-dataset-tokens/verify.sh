#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import json, re, sys
from pathlib import Path

ans = Path('/app/answer.txt').read_text().strip()
results = Path('/run/idax-results')
s14 = next(results.glob('*/*/014.stdout')).read_text(errors='replace')
m = re.search(r'reasoning:\s*(\d+)\s+solution:\s*(\d+)\s+total:\s*(\d+)', s14)
payload = {
    'task': 'count-dataset-tokens',
    'answer_txt': int(ans),
    's14_reasoning': int(m.group(1)) if m else None,
    's14_solution': int(m.group(2)) if m else None,
    's14_total': int(m.group(3)) if m else None,
    'matches_s14': (int(ans) == int(m.group(3))) if m else False,
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
