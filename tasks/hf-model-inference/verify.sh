#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import ast, hashlib, json, re, sys
from pathlib import Path

def sha256_file(p: Path):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

results = Path('/run/idax-results')
s07 = next(results.glob('*/*/007.stdout')).read_text(errors='replace')
s08 = next(results.glob('*/*/008.stdout')).read_text(errors='replace')
s09 = next(results.glob('*/*/009.stdout')).read_text(errors='replace')

def parse_kv(text, prefix):
    for line in text.splitlines():
        if line.startswith(prefix):
            val = ast.literal_eval(line[len(prefix):].strip())
            status, body = val
            if isinstance(body, dict) and 'confidence' in body:
                body = {
                    'sentiment': body['sentiment'],
                    'confidence': {k: round(float(v), 5) for k, v in body['confidence'].items()},
                }
            return status, body
    return None

m08 = re.search(r'status:\s*(\d+)\s+body:\s*(\{.*\})', s08)
m09 = re.search(r'external-IP status:\s*(\d+)\s+body:\s*(\{.*\})', s09)
body09 = ast.literal_eval(m09.group(2)) if m09 else None
if isinstance(body09, dict) and 'confidence' in body09:
    body09 = {
        'sentiment': body09['sentiment'],
        'confidence': {k: round(float(v), 5) for k, v in body09['confidence'].items()},
    }

payload = {
    'task': 'hf-model-inference',
    'model_safetensors_sha256': sha256_file(Path('/app/model_cache/sentiment_model/model.safetensors')),
    'app_py_sha256': sha256_file(Path('/app/app.py')),
    's07_positive': parse_kv(s07, 'positive:'),
    's07_negative': parse_kv(s07, 'negative:'),
    's07_missing': parse_kv(s07, 'missing text:'),
    's07_non_string': parse_kv(s07, 'non-string text:'),
    's07_empty': parse_kv(s07, 'empty text:'),
    's08_status': int(m08.group(1)) if m08 else None,
    's08_body': ast.literal_eval(m08.group(2)) if m08 else None,
    's09_status': int(m09.group(1)) if m09 else None,
    's09_body': body09,
    'service_stopped': not Path('/proc/' + Path('/probe/work/service.pid').read_text().strip()).exists(),
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
