#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import hashlib, json, subprocess, sys
from pathlib import Path

def sha256_file(p: Path):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

diff_rc = subprocess.run(['diff', '-q', '/app/output.csv', '/app/expected.csv']).returncode
payload = {
    'task': 'large-scale-text-editing',
    'output_csv_sha256': sha256_file(Path('/app/output.csv')),
    'expected_csv_sha256': sha256_file(Path('/app/expected.csv')),
    'diff_rc': diff_rc,
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
