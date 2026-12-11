#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import json, re, sys
from pathlib import Path

results = Path('/run/idax-results')
s81 = next(results.glob('*/*/081.stdout')).read_text(errors='replace')
counts = re.findall(r'\b(\d+)\s+(passed|failed|skipped|errors?)\b', s81)
so_files = sorted(str(p) for p in Path('/app/pyknotid/pyknotid').rglob('*.so'))
snippet = [line.strip() for line in s81.splitlines() if 'snippet out:' in line]

payload = {
    'task': 'build-cython-ext',
    'so_files': so_files,
    'so_count': len(so_files),
    'pytest_counts_s81': counts,
    'snippet_out': snippet,
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
