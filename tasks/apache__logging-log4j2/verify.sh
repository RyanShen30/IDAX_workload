#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import json, sys
from pathlib import Path

workdir = Path('/data/project/apache__logging-log4j2@204d8251295dfa816b9b28d8d9cfaebab500f415')
results = Path('/run/idax-results')
s09 = next(results.glob('*/*/009.stdout')).read_text(errors='replace')
build_success = 'BUILD SUCCESS' in s09
class_files = sorted(str(p.relative_to(workdir)) for p in workdir.glob('*/target/classes/**/*.class'))
modules_built = sorted({p.split('/')[0] for p in class_files})
assert build_success, 'Maven compile did not report BUILD SUCCESS'
assert len(class_files) > 500, f'Too few compiled classes: {len(class_files)}'
payload = {
    'task': 'apache__logging-log4j2',
    'build_success': build_success,
    'compiled_class_count': len(class_files),
    'modules_built_count': len(modules_built),
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
