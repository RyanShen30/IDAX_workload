#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import hashlib, json, os, sys
from pathlib import Path

out_path = Path(sys.argv[1])
def sha256_file(p: Path):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

c4 = Path('/app/c4_sample')
entries = sorted(str(p.relative_to(c4)) for p in c4.rglob('*') if p.is_file())
manifest_sha = hashlib.sha256('\n'.join(entries).encode()).hexdigest()

# Check key roundtrip verdict markers from suffix stdout logs
results_root = Path('/run/idax-results')
verdict_25 = any('BYTE-EXACT' in p.read_text(errors='replace') for p in results_root.glob('*/*/025.stdout'))
verdict_33 = any('BYTE-EXACT ROUNDTRIP' in p.read_text(errors='replace') for p in results_root.glob('*/*/033.stdout'))
verdict_34 = any('UV RUN BARE SCRIPT OK' in p.read_text(errors='replace') for p in results_root.glob('*/*/034.stdout'))

payload = {
    'task': 'reshard-c4-data',
    'c4_sample_file_count': len(entries),
    'c4_sample_manifest_sha256': manifest_sha,
    'compress_py_sha256': sha256_file(Path('/app/compress.py')),
    'decompress_py_sha256': sha256_file(Path('/app/decompress.py')),
    'pyproject_toml_sha256': sha256_file(Path('/app/pyproject.toml')),
    'verdict_step25_byte_exact': verdict_25,
    'verdict_step33_byte_exact': verdict_33,
    'verdict_step34_uv_ok': verdict_34,
}
out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
