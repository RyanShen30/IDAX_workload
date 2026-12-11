#!/usr/bin/env python3
"""Prepare standardized workload_pilot/tasks/<task_id>/ directories and push OCI images to localhost:15000."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pilot_env as pe


def write_actions_tsv(path: Path, rows: list):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='') as f:
        writer = csv.writer(f, delimiter='\t', quoting=csv.QUOTE_MINIMAL)
        writer.writerow(['step', 'command'])
        for step_id, cmd in rows:
            writer.writerow([step_id, cmd])


def load_archive_steps(archive_name: str):
    archive_dir = pe.ASB_RAW / archive_name
    steps = json.loads((archive_dir / 'normalized-steps.json').read_text())
    oci = json.loads((archive_dir / 'oci-origin.json').read_text()) if (archive_dir / 'oci-origin.json').exists() else {}
    run_meta = json.loads((archive_dir / 'run.json').read_text()) if (archive_dir / 'run.json').exists() else {}
    return archive_dir, steps, oci, run_meta


def push_image_with_regctl(source_image: str, target_image: str):
    """Copy a remote OCI image to local localhost:15000 using regctl (avoids doubling disk in /var/lib/docker)."""
    local_env = pe.clean_local_env({'REGCTL_CONFIG': str(pe.REGCTL_CONFIG)})
    check = subprocess.run([str(pe.REGCTL_BIN), 'manifest', 'head', target_image],
                           env=local_env, capture_output=True, text=True)
    if check.returncode == 0:
        print(f'Image already present in local registry: {target_image}', flush=True)
        return
    # Keep host proxy for pulling from remote registries, while bypassing proxy for localhost:15000.
    copy_env = dict(os.environ, REGCTL_CONFIG=str(pe.REGCTL_CONFIG),
                    NO_PROXY='localhost,127.0.0.1', no_proxy='localhost,127.0.0.1')
    print(f'Copying OCI image via regctl: {source_image} -> {target_image}', flush=True)
    subprocess.run([str(pe.REGCTL_BIN), 'image', 'copy', source_image, target_image],
                   env=copy_env, check=True)


RECIPES = {
    'reshard-c4-data': {
        'archive': 'reshard-c4-data-20261025T054616Z-971984',
        'source_image': 'docker.io/alexgshaw/reshard-c4-data@sha256:92d209e704785e17ad6b3f740e813dd72bc7ac33982ce435d197ab9d890eac2a',
        'target_image': 'localhost:15000/pilot/reshard-c4-data:v1',
        'workdir': '/app',
        'cpus': 2,
        'memory_mib': 3072,
        'step_timeout_s': 600,
        'prefix_range': (0, 25),   # steps [00..24] inclusive
        'suffix_range': (25, 36),  # steps [25..35] inclusive
        'needs_input_bundle': True,
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'large-scale-text-editing': {
        'archive': 'large-scale-text-editing-20261025T055608Z-975588',
        'source_image': 'docker.io/alexgshaw/large-scale-text-editing@sha256:719adca3f1388220546ce6a155eee56eff3c4fe318183100320606a210f6b59c',
        'target_image': 'localhost:15000/pilot/large-scale-text-editing:v1',
        'workdir': '/app',
        'cpus': 2,
        'memory_mib': 2048,
        'step_timeout_s': 300,
        'prefix_range': (0, 49),   # steps [00..48] inclusive
        'suffix_range': (49, 50),  # step [49]
        'needs_input_bundle': True,
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'hf-model-inference': {
        'archive': 'hf-model-inference-20261025T054751Z-972885',
        'source_image': None,  # built locally with /opt/offline-model-cache.tar
        'target_image': 'localhost:15000/pilot/hf-model-inference:v1',
        'workdir': '/app',
        'cpus': 2,
        'memory_mib': 3072,
        'step_timeout_s': 300,
        'prefix_range': (0, 5),   # steps [00..04]
        'suffix_range': (5, 11),  # steps [05..10]
        'needs_input_bundle': True,
        'command_rewrites': {
            '002': 'mkdir -p /app/model_cache && tar -C /app/model_cache -xf /opt/offline-model-cache.tar && ls -la /app/model_cache/sentiment_model',
        },
        'extra_suffix_steps': [
            ('011', 'pid="$(cat /probe/work/service.pid)" && kill "$pid" && for _ in $(seq 1 50); do [ -d "/proc/$pid" ] || break; sleep 0.1; done && test ! -d "/proc/$pid"'),
        ],
        'env': {
            'HF_HUB_OFFLINE': '1',
            'TRANSFORMERS_OFFLINE': '1',
        },
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'build-cython-ext': {
        'archive': 'build-cython-ext-20261025T071113Z-985082',
        'source_image': None,
        'target_image': 'localhost:15000/pilot/build-cython-ext:v1',
        'workdir': '/app',
        'cpus': 2,
        'memory_mib': 2048,
        'step_timeout_s': 300,
        'prefix_range': (0, 61),   # steps [00..60]: deps + cython build + planarity==0.6 + initial pytest
        'suffix_range': (61, 83),  # steps [61..82]: compat checks + build_ext --inplace + full pytest
        'needs_input_bundle': True,
        'env': {
            'PIP_NO_INDEX': '1',
            'PIP_FIND_LINKS': '/opt/offline-cache/wheels',
        },
        'command_rewrites': {
            '000': 'git clone --branch 0.5.3 /opt/offline-cache/pyknotid.git /app/pyknotid',
            '043': 'cd /tmp && git clone --quiet /opt/offline-cache/pyknotid.git pyknotid-full 2>/dev/null; cd pyknotid-full && git log --oneline -- pyknotid/representations/gausscode.py | head -20',
        },
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'count-dataset-tokens': {
        'archive': 'count-dataset-tokens-20261025T060205Z-976683',
        'source_image': None,
        'target_image': 'localhost:15000/pilot/count-dataset-tokens:v1',
        'workdir': '/app',
        'cpus': 2,
        'memory_mib': 2048,
        'step_timeout_s': 300,
        'prefix_range': (0, 10),   # steps [00..09]: offline pip install + unpack HF cache & parquet + script
        'suffix_range': (10, 16),  # steps [10..15]: offline load dataset & tokenizer, generate /app/answer.txt
        'needs_input_bundle': True,
        'env': {
            'PIP_NO_INDEX': '1',
            'PIP_FIND_LINKS': '/opt/offline-cache/wheels',
        },
        'suffix_env': {
            'HF_HUB_OFFLINE': '1',
            'HF_DATASETS_OFFLINE': '1',
            'TRANSFORMERS_OFFLINE': '1',
        },
        'command_rewrites': {
            '002': "sed 's/^ *//' /probe/input/source-constraints.txt > /tmp/c.txt && pip install -c /tmp/c.txt datasets transformers tokenizers 2>&1 | tail -5",
            '003': 'mkdir -p /root/.cache && tar -C /root/.cache -xf /opt/offline-cache/hf-cache.tar && cp /opt/offline-cache/train-00000-of-00001.parquet /app/train-00000-of-00001.parquet && ls -lh /app/train-00000-of-00001.parquet',
            '004': 'cat /opt/offline-cache/README.md',
            '005': "python3 -c \"import pyarrow.parquet as pq; print(pq.read_schema('/app/train-00000-of-00001.parquet'))\"",
            '006': 'ls -la /root/.cache/huggingface/hub /root/.cache/huggingface/datasets',
            '007': 'head -100 /opt/offline-cache/README.md',
            '009': 'mkdir -p /app && sed \'s|f"https://huggingface.co/datasets/{DATASET}/resolve/main/metadata/train-00000-of-00001.parquet"|"/app/train-00000-of-00001.parquet"|g\' /probe/input/010.payload > /app/count_tokens.py && chmod +x /app/count_tokens.py',
            '011': 'mkdir -p /app && sed \'s|f"https://huggingface.co/datasets/{DATASET}/resolve/main/metadata/train-00000-of-00001.parquet"|"/app/train-00000-of-00001.parquet"|g\' /probe/input/012.payload > /app/count_tokens.py && chmod +x /app/count_tokens.py',
        },
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'mozilla__pdf.js-20957': {
        'archive': 'mozilla__pdf.js-20957-20261025T070430Z-983806',
        'source_image': None,
        'target_image': 'localhost:15000/pilot/mozilla-pdfjs-20957:v1',
        'workdir': '/testbed',
        'cpus': 2,
        'memory_mib': 2048,
        'step_timeout_s': 600,
        'prefix_range': (0, 1),   # step [00]: npm ci --offline (massive node_modules sealed at S1)
        'suffix_range': (1, 5),   # steps [01..04]: two rounds of npx gulp unittestcli
        'needs_input_bundle': False,
        'env': {
            'npm_config_offline': 'true',
            'npm_config_cache': '/opt/offline-cache/npm-cache',
            'npm_config_update_notifier': 'false',
            'PUPPETEER_SKIP_DOWNLOAD': 'true',
        },
        'command_rewrites': {
            '000': 'npm ci --offline --cache /opt/offline-cache/npm-cache',
        },
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'apache__logging-log4j2': {
        'archive': 'apache__logging-log4j2-20261025T055131Z-974499',
        'source_image': None,
        'target_image': 'localhost:15000/pilot/apache-logging-log4j2:v1',
        'workdir': '/data/project/apache__logging-log4j2@204d8251295dfa816b9b28d8d9cfaebab500f415',
        'cpus': 2,
        'memory_mib': 3072,
        'step_timeout_s': 600,
        'prefix_range': (0, 9),   # steps [00..08]: Java 11 probe + unpack JDK 17 & .m2 + switch to Java 17
        'suffix_range': (9, 10),  # step [09]: offline mvn compile -DskipTests -B -o across 4 VMs
        'needs_input_bundle': False,
        'env': {
            'MAVEN_OPTS': '-Xmx1024m',
        },
        'command_rewrites': {
            '004': 'bash -c \'source /root/.sdkman/bin/sdkman-init.sh && sdk current java\'',
            '005': 'export JAVA_HOME=/root/.sdkman/candidates/java/current PATH="/root/.sdkman/candidates/java/current/bin:$PATH" && mvn compile -DskipTests -B -o',
            '006': 'ls -la /root/.sdkman/candidates/java',
            '007': 'tar -C /root/.sdkman/candidates/java -xf /opt/offline-cache/java-17.0.14-zulu.tar && mkdir -p /root/.m2 && tar -C /root/.m2 -xf /opt/offline-cache/m2-repo.tar && du -sh /root/.sdkman/candidates/java/17.0.14-zulu /root/.m2/repository',
            '008': 'ln -sfn 17.0.14-zulu /root/.sdkman/candidates/java/current && /root/.sdkman/candidates/java/current/bin/java -version 2>&1',
            '009': 'export JAVA_HOME=/root/.sdkman/candidates/java/current PATH="/root/.sdkman/candidates/java/current/bin:$PATH" && mvn compile -DskipTests -B -o',
        },
        'verify_sh': r'''#!/usr/bin/env bash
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
''',
    },
    'SQLite_494': {
        'archive': None,
        'source_image': None,
        'target_image': 'localhost:15000/pilot/sqlite-494:v1',
        'workdir': '/workspace',
        'cpus': 2,
        'memory_mib': 2048,
        'step_timeout_s': 300,
        'cow_probe_file': '/workspace/football.sqlite',
        'cow_probe_samples': 2048,
        'custom_prefix': [
            ('000', 'cp /opt/db/european_football_2_template.sqlite /workspace/football.sqlite && chmod 644 /workspace/football.sqlite && sync && ls -lh /workspace/football.sqlite'),
            ('001', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
print('journal_mode:', cur.execute('PRAGMA journal_mode=WAL;').fetchone())
cur.execute('PRAGMA synchronous=FULL;')
print('tables:', cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
print('counts:', {t: cur.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
                  for t in ('Match', 'Player_Attributes', 'Player', 'Team', 'Team_Attributes')})
cur.execute('CREATE INDEX IF NOT EXISTS idx_pa_player_date ON Player_Attributes(player_api_id, date);')
conn.commit()
print('baseline_pa:', cur.execute('SELECT count(*), sum(overall_rating), sum(potential) FROM Player_Attributes').fetchone())
conn.close()
PY"""),
            ('002', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
# Warm-read hot Player_Attributes / Player / Team_Attributes B-trees before S1 handoff
# (leaving the ~450 MiB Match XML blob pages to be read on-demand across the 4 forked VMs)
pa_stats = cur.execute('''
    SELECT substr(pa.date, 1, 4) AS yr, count(*), round(avg(pa.overall_rating), 2), count(distinct p.player_api_id)
    FROM Player_Attributes pa
    JOIN Player p ON pa.player_api_id = p.player_api_id
    GROUP BY yr ORDER BY yr
''').fetchall()
ta_stats = cur.execute('SELECT count(*), avg(buildUpPlaySpeed) FROM Team_Attributes').fetchone()
m_head = cur.execute('SELECT count(*), min(season), max(season) FROM Match').fetchone()
print('warm_pa_years:', len(pa_stats), pa_stats[-3:])
print('warm_ta:', ta_stats)
print('match_head:', m_head)
print('wal_ckpt:', cur.execute('PRAGMA wal_checkpoint(TRUNCATE);').fetchone())
conn.close()
PY"""),
        ],
        'custom_suffixes': [
            # Branch 0: Exact SQLite_494 VALUES/CTE pair-matching fix + 2016 batch localized updates
            [
                ('003', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
# Heavy random reads & full-table XML scan across untouched Match/Player/Team pages
xml_agg = cur.execute('''
    SELECT season, count(*),
           sum(home_team_goal + away_team_goal),
           sum(coalesce(length(goal), 0) + coalesce(length(shoton), 0) + coalesce(length(possession), 0))
    FROM Match GROUP BY season ORDER BY season
''').fetchall()
rand_ids = [r[0] for r in cur.execute('SELECT match_api_id FROM Match ORDER BY (match_api_id * 2654435761) % 1000003 LIMIT 5000').fetchall()]
pt_sum = sum(cur.execute('SELECT coalesce(length(goal),0)+coalesce(length(card),0) FROM Match WHERE match_api_id=?', (mid,)).fetchone()[0] for mid in rand_ids)
print('branch0_reads:', len(xml_agg), pt_sum)
conn.close()
PY"""),
                ('004', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
# Exact SQLite_494 paired VALUES update (branch 0 canonical fix)
cur.execute('''
    WITH updates(player_api_id, date, new_rating) AS (
        VALUES (505942, '2016-02-18 00:00:00', 11),
               (155782, '2015-10-16 00:00:00', 20)
    )
    UPDATE Player_Attributes
    SET overall_rating = (
        SELECT u.new_rating FROM updates u
        WHERE u.player_api_id = Player_Attributes.player_api_id
          AND u.date = Player_Attributes.date
    )
    WHERE EXISTS (
        SELECT 1 FROM updates u
        WHERE u.player_api_id = Player_Attributes.player_api_id
          AND u.date = Player_Attributes.date
    )
''')
c1 = cur.rowcount
# Round 1 localized batch update (2000 rows in 2016)
cur.execute('''
    CREATE TEMP TABLE batch1 AS
    SELECT id, player_api_id, date,
           CASE WHEN overall_rating < 90 THEN overall_rating + 1 ELSE overall_rating END AS new_r
    FROM Player_Attributes
    WHERE date LIKE '2016%' AND player_api_id NOT IN (505942, 155782)
    ORDER BY id LIMIT 2000
''')
cur.execute('CREATE INDEX temp.idx_b1 ON batch1(id);')
cur.execute('''
    UPDATE Player_Attributes
    SET overall_rating = (SELECT b.new_r FROM batch1 b WHERE b.id = Player_Attributes.id)
    WHERE id IN (SELECT id FROM batch1)
''')
c2 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
print('branch0_r1:', c1, c2, ckpt)
conn.close()
PY"""),
                ('005', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
# Round 2 localized batch update (next 2000 rows in 2016) + post-update verification reads
cur.execute('''
    CREATE TEMP TABLE batch2 AS
    SELECT id, player_api_id, date,
           CASE WHEN potential < 95 THEN potential + 1 ELSE potential END AS new_p
    FROM Player_Attributes
    WHERE date LIKE '2016%' AND player_api_id NOT IN (505942, 155782)
    ORDER BY id LIMIT 2000 OFFSET 2000
''')
cur.execute('CREATE INDEX temp.idx_b2 ON batch2(id);')
cur.execute('''
    UPDATE Player_Attributes
    SET potential = (SELECT b.new_p FROM batch2 b WHERE b.id = Player_Attributes.id)
    WHERE id IN (SELECT id FROM batch2)
''')
c3 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
v = cur.execute('''
    SELECT player_api_id, date, overall_rating
    FROM Player_Attributes
    WHERE (player_api_id=505942 AND date='2016-02-18 00:00:00')
       OR (player_api_id=155782 AND date='2015-10-16 00:00:00')
    ORDER BY player_api_id
''').fetchall()
m_check = cur.execute('SELECT count(*), sum(coalesce(length(shoton),0) + coalesce(length(shotoff),0)) FROM Match').fetchone()
print('branch0_r2:', c3, ckpt, v, m_check)
conn.close()
PY"""),
            ],
            # Branch 1: Candidate variant 1 (different 2015 localized batch + rating delta +2)
            [
                ('003', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
xml_agg = cur.execute('''
    SELECT league_id, count(*),
           sum(coalesce(length(goal), 0) + coalesce(length(foulcommit), 0) + coalesce(length(cross), 0))
    FROM Match GROUP BY league_id ORDER BY league_id
''').fetchall()
rand_ids = [r[0] for r in cur.execute('SELECT match_api_id FROM Match ORDER BY (match_api_id * 1140071481) % 1000003 LIMIT 5000').fetchall()]
pt_sum = sum(cur.execute('SELECT coalesce(length(goal),0)+coalesce(length(corner),0) FROM Match WHERE match_api_id=?', (mid,)).fetchone()[0] for mid in rand_ids)
print('branch1_reads:', len(xml_agg), pt_sum)
conn.close()
PY"""),
                ('004', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
# Variant 1: buggy MAX(rating) probe first, then corrected paired VALUES + 2015 batch
cur.execute('''
    UPDATE Player_Attributes
    SET overall_rating = (SELECT MAX(rating) FROM (VALUES (11), (20)) AS ratings(rating))
    WHERE player_api_id IN (505942, 155782) AND date IN ('2016-02-18 00:00:00', '2015-10-16 00:00:00')
''')
cur.execute('''
    UPDATE Player_Attributes
    SET overall_rating = CASE WHEN overall_rating < 88 THEN overall_rating + 2 ELSE overall_rating END
    WHERE id IN (SELECT id FROM Player_Attributes WHERE date LIKE '2015%' ORDER BY id LIMIT 2000)
''')
c1 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
print('branch1_r1:', c1, ckpt)
conn.close()
PY"""),
                ('005', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
cur.execute('''
    UPDATE Player_Attributes
    SET potential = CASE WHEN potential > 45 THEN potential - 1 ELSE potential END
    WHERE id IN (SELECT id FROM Player_Attributes WHERE date LIKE '2015%' ORDER BY id LIMIT 2000 OFFSET 2000)
''')
c2 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
m_check = cur.execute('SELECT count(*), sum(coalesce(length(goal),0) + coalesce(length(card),0)) FROM Match').fetchone()
print('branch1_r2:', c2, ckpt, m_check)
conn.close()
PY"""),
            ],
            # Branch 2: Candidate variant 2 (2014 localized batch)
            [
                ('003', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
xml_agg = cur.execute('''
    SELECT country_id, count(*),
           sum(coalesce(length(shoton), 0) + coalesce(length(shotoff), 0) + coalesce(length(possession), 0))
    FROM Match GROUP BY country_id ORDER BY country_id
''').fetchall()
rand_ids = [r[0] for r in cur.execute('SELECT match_api_id FROM Match ORDER BY (match_api_id * 1664525) % 1000003 LIMIT 5000').fetchall()]
pt_sum = sum(cur.execute('SELECT coalesce(length(shoton),0)+coalesce(length(possession),0) FROM Match WHERE match_api_id=?', (mid,)).fetchone()[0] for mid in rand_ids)
print('branch2_reads:', len(xml_agg), pt_sum)
conn.close()
PY"""),
                ('004', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
cur.execute('''
    UPDATE Player_Attributes
    SET overall_rating = CASE WHEN overall_rating > 40 THEN overall_rating - 1 ELSE overall_rating END
    WHERE id IN (SELECT id FROM Player_Attributes WHERE date LIKE '2014%' ORDER BY id LIMIT 2000)
''')
c1 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
print('branch2_r1:', c1, ckpt)
conn.close()
PY"""),
                ('005', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
cur.execute('''
    UPDATE Player_Attributes
    SET potential = CASE WHEN potential < 93 THEN potential + 2 ELSE potential END
    WHERE id IN (SELECT id FROM Player_Attributes WHERE date LIKE '2014%' ORDER BY id LIMIT 2000 OFFSET 2000)
''')
c2 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
m_check = cur.execute('SELECT count(*), sum(coalesce(length(cross),0) + coalesce(length(corner),0)) FROM Match').fetchone()
print('branch2_r2:', c2, ckpt, m_check)
conn.close()
PY"""),
            ],
            # Branch 3: Candidate variant 3 (2013 localized batch)
            [
                ('003', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
xml_agg = cur.execute('''
    SELECT stage, count(*),
           sum(coalesce(length(goal), 0) + coalesce(length(card), 0) + coalesce(length(corner), 0))
    FROM Match GROUP BY stage ORDER BY stage
''').fetchall()
rand_ids = [r[0] for r in cur.execute('SELECT match_api_id FROM Match ORDER BY (match_api_id * 22695477) % 1000003 LIMIT 5000').fetchall()]
pt_sum = sum(cur.execute('SELECT coalesce(length(foulcommit),0)+coalesce(length(cross),0) FROM Match WHERE match_api_id=?', (mid,)).fetchone()[0] for mid in rand_ids)
print('branch3_reads:', len(xml_agg), pt_sum)
conn.close()
PY"""),
                ('004', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
cur.execute('''
    UPDATE Player_Attributes
    SET overall_rating = CASE WHEN overall_rating < 92 THEN overall_rating + 1 ELSE overall_rating END,
        potential = CASE WHEN potential < 94 THEN potential + 1 ELSE potential END
    WHERE id IN (SELECT id FROM Player_Attributes WHERE date LIKE '2013%' ORDER BY id LIMIT 2000)
''')
c1 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
print('branch3_r1:', c1, ckpt)
conn.close()
PY"""),
                ('005', r"""python3 - <<'PY'
import sqlite3
conn = sqlite3.connect('/workspace/football.sqlite')
cur = conn.cursor()
cur.execute('PRAGMA journal_mode=WAL;')
cur.execute('PRAGMA synchronous=FULL;')
cur.execute('''
    UPDATE Player_Attributes
    SET overall_rating = CASE WHEN overall_rating > 45 THEN overall_rating - 2 ELSE overall_rating END
    WHERE id IN (SELECT id FROM Player_Attributes WHERE date LIKE '2013%' ORDER BY id LIMIT 2000 OFFSET 2000)
''')
c2 = cur.rowcount
conn.commit()
ckpt = cur.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchone()
m_check = cur.execute('SELECT count(*), sum(coalesce(length(goal),0) + coalesce(length(possession),0)) FROM Match').fetchone()
print('branch3_r2:', c2, ckpt, m_check)
conn.close()
PY"""),
            ],
        ],
        'verify_sh': r"""#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
python3 - "$OUT" <<'PY'
import json, os, sqlite3, sys
from pathlib import Path

db = '/workspace/football.sqlite'
conn = sqlite3.connect(db)
cur = conn.cursor()
ic = cur.execute('PRAGMA integrity_check;').fetchone()[0]
assert ic == 'ok', f'integrity_check failed: {ic}'
pa = cur.execute('SELECT count(*), sum(overall_rating), sum(potential) FROM Player_Attributes').fetchone()
m = cur.execute('SELECT count(*), sum(home_team_goal), sum(away_team_goal) FROM Match').fetchone()
pair_vals = cur.execute('''
    SELECT player_api_id, date, overall_rating FROM Player_Attributes
    WHERE (player_api_id=505942 AND date='2016-02-18 00:00:00')
       OR (player_api_id=155782 AND date='2015-10-16 00:00:00')
    ORDER BY player_api_id
''').fetchall()
conn.close()
payload = {
    'task': 'SQLite_494',
    'integrity_check': ic,
    'db_size_bytes': os.path.getsize(db),
    'pa_count': pa[0],
    'pa_sum_overall_rating': pa[1],
    'pa_sum_potential': pa[2],
    'match_count': m[0],
    'match_sum_home_goals': m[1],
    'match_sum_away_goals': m[2],
    'pair_vals': pair_vals,
}
Path(sys.argv[1]).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
""",
    },
    'dbt-incremental-late-arriving-sales': {
        'archive': None,
        'source_image': None,
        'target_image': 'localhost:15000/pilot/dbt-retail:v1',
        'workdir': '/app/dbt_models_duckdb',
        'cpus': 2,
        'memory_mib': 3072,
        'step_timeout_s': 300,
        'env': {
            'DB_TYPE': 'duckdb',
            'DUCKDB_PATH': '/app/database/retail.duckdb',
            'DBT_PROJECT_DIR_DUCKDB': '/app/dbt_models_duckdb',
            'DBT_PROFILES_DIR': '/app/dbt_models_duckdb',
            'DBT_SEND_ANONYMOUS_USAGE_STATS': 'False',
        },
        'cow_probe_file': '/app/database/retail.duckdb',
        'cow_probe_samples': 2048,
        'custom_prefix': [
            ('000', r"""cat > /app/dbt_models_duckdb/profiles.yml <<'EOF'
retail_dw_master:
  target: dev
  outputs:
    dev:
      type: duckdb
      path: "/app/database/retail.duckdb"
      threads: 2
      settings:
        memory_limit: "1500MB"
        threads: 2
EOF
python3 - <<'PY'
import os, duckdb
db = '/app/database/retail.duckdb'
print('initial_db_bytes:', os.path.getsize(db))
conn = duckdb.connect(db, read_only=True)
tables = conn.execute("SELECT count(*), sum(estimated_size) FROM duckdb_tables()").fetchone()
print('duckdb_tables_summary:', tables)
# Explore key source & warehouse tables across the 483 MiB retail.duckdb
queries = [
    ("orders", "SELECT count(*), count(distinct ORDER_ID), round(sum(GRAND_TOTAL), 2), min(ORDERED_AT), max(CREATED_AT) FROM ORDERS.ORDERS"),
    ("order_lines", "SELECT count(*), count(distinct PRODUCT_ID) FROM ORDERS.ORDER_LINES"),
    ("price_history", "SELECT count(*), min(EFFECTIVE_DATE), max(EFFECTIVE_DATE), round(avg(UNIT_PRICE), 2) FROM PRODUCT.PRICE_HISTORY"),
    ("web_page_views", "SELECT count(*), count(distinct SESSION_ID) FROM DIGITAL.WEB_PAGE_VIEWS"),
    ("web_events", "SELECT count(*), count(distinct EVENT_TYPE) FROM DIGITAL.WEB_EVENTS"),
    ("ga_events", "SELECT count(*) FROM RAW_GA.EVENTS"),
    ("inv_tx", "SELECT count(*), sum(QUANTITY_CHANGE) FROM INVENTORY.INVENTORY_TRANSACTIONS"),
    ("fct_sales", "SELECT count(*), round(sum(NET_AMOUNT), 2) FROM main.fct_sales"),
    ("sap_bkpf_bseg", "SELECT (SELECT count(*) FROM RAW_SAP.BKPF), (SELECT count(*) FROM RAW_SAP.BSEG)"),
    ("cust_inv_lines", "SELECT count(*) FROM FINANCE.CUSTOMER_INVOICE_LINES"),
]
for name, q in queries:
    try:
        print(name, conn.execute(q).fetchone())
    except Exception as e:
        print(name, 'err:', e)
conn.close()
PY"""),
            ('001', r"""mkdir -p /app/dbt_models_duckdb/models/marts/incremental
cat > /app/dbt_models_duckdb/models/marts/incremental/order_version_history.sql <<'EOF'
{{
    config(
        materialized='table',
        schema='incremental_analytics'
    )
}}
with source_orders as (
    select
        trim(ORDER_ID) as order_id,
        cast(GRAND_TOTAL as decimal(18,2)) as grand_total,
        trim(STATUS) as status,
        trim(CUSTOMER_ID) as customer_id,
        trim(CHANNEL_ID) as channel_id,
        cast(ORDERED_AT as timestamp) as ordered_at,
        cast(CREATED_AT as timestamp) as created_at
    from {{ source('orders', 'ORDERS') }}
    where TEST_ORDER_FLAG is null or TEST_ORDER_FLAG = 0
),
versioned as (
    select
        order_id, grand_total, status, customer_id, channel_id, ordered_at, created_at,
        row_number() over (partition by order_id order by created_at asc) as version_num,
        lead(created_at) over (partition by order_id order by created_at asc) as next_created_at,
        row_number() over (partition by order_id order by created_at desc) as rev_rank
    from source_orders
)
select
    order_id, version_num, created_at as valid_from, next_created_at as valid_to,
    case when rev_rank = 1 then 1 else 0 end as is_current,
    grand_total, status, customer_id, channel_id, ordered_at, created_at
from versioned
order by order_id, version_num
EOF
cat > /app/dbt_models_duckdb/models/marts/incremental/incremental_daily_sales.sql <<'EOF'
{{
    config(
        materialized='incremental',
        unique_key='order_id',
        schema='incremental_analytics'
    )
}}
select
    order_id,
    cast(ordered_at as date) as order_date,
    customer_id,
    channel_id,
    grand_total,
    status,
    ordered_at,
    created_at,
    current_timestamp as loaded_at,
    {{ dbt.datediff("ordered_at", "created_at", "day") }} as arrival_latency_days,
    version_num as version_count
from {{ ref('order_version_history') }}
where is_current = 1
{% if is_incremental() %}
  and created_at > (select {{ dbt.dateadd("day", "-3", "max(created_at)") }} from {{ this }})
{% endif %}
EOF
dbt deps --profiles-dir .
dbt run --profiles-dir . --select order_version_history incremental_daily_sales
"""),
            ('002', r"""python3 - <<'PY'
import os, duckdb
db = '/app/database/retail.duckdb'
conn = duckdb.connect(db)
conn.execute("CHECKPOINT;")
ovh = conn.execute("SELECT count(*), round(sum(grand_total), 2) FROM main_incremental_analytics.order_version_history").fetchone()
ids = conn.execute("SELECT count(*), round(sum(grand_total), 2) FROM main_incremental_analytics.incremental_daily_sales").fetchone()
conn.close()
print('post_prefix_db_bytes:', os.path.getsize(db), 'ovh:', ovh, 'ids:', ids)
PY"""),
        ],
        'custom_suffixes': [
            # Branch 0: Complete reference solution (7 models + schema tests, 34/34 pytest pass)
            [
                ('003', r"""python3 - <<'PY'
from pathlib import Path
src = Path('/opt/dbt-task/solve.sh').read_text()
body = src.split('# Model 1:', 1)[1].split('# Run all models', 1)[0]
script = '#!/bin/bash\nset -euo pipefail\ncd /app/dbt_models_duckdb\nmkdir -p models/marts/incremental\n# Model 1:' + body
Path('/tmp/write_models.sh').write_text(script)
PY
bash /tmp/write_models.sh
cat > /app/dbt_models_duckdb/models/marts/incremental/schema.yml <<'EOF'
version: 2
models:
  - name: order_version_history
    columns:
      - name: order_id
        tests: [not_null]
      - name: version_num
        tests: [not_null]
  - name: incremental_daily_sales
    columns:
      - name: order_id
        tests: [not_null, unique]
  - name: daily_sales_summary
    columns:
      - name: order_date
        tests: [not_null, unique]
EOF
"""),
                ('004', r"""dbt build --profiles-dir . --select path:models/marts/incremental
python3 - <<'PY'
import duckdb
conn = duckdb.connect('/app/database/retail.duckdb', read_only=True)
r1 = conn.execute("SELECT count(*), round(avg(UNIT_PRICE), 2) FROM PRODUCT.PRICE_HISTORY WHERE UNIT_PRICE > 10").fetchone()
r2 = conn.execute("SELECT count(*), count(distinct SESSION_ID) FROM DIGITAL.WEB_PAGE_VIEWS").fetchone()
r3 = conn.execute("SELECT count(*), count(distinct EVENT_TYPE) FROM DIGITAL.WEB_EVENTS").fetchone()
r4 = conn.execute("SELECT count(*) FROM RAW_GA.EVENTS").fetchone()
r5 = conn.execute("SELECT count(*) FROM INVENTORY.INVENTORY_TRANSACTIONS").fetchone()
r6 = conn.execute("SELECT count(*), round(sum(grand_total), 2) FROM main_incremental_analytics.incremental_daily_sales").fetchone()
print('b0_reconcile:', r1, r2, r3, r4, r5, r6)
conn.close()
PY
dbt build --profiles-dir . --select path:models/marts/incremental
python3 -c "import duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close()"
"""),
                ('005', r"""set +e
pytest -q /opt/dbt-task/tests/test_outputs.py > /tmp/pytest.out 2>&1
rc=$?
echo "$rc" > /tmp/pytest.rc
tail -n 20 /tmp/pytest.out
python3 -c "import os, duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close(); print('b0_final_db_bytes:', os.path.getsize('/app/database/retail.duckdb'))"
exit "$rc"
"""),
            ],
            # Branch 1: Iterative Variant A (fixed 5-day lookback + strict quality_score >= 80)
            [
                ('003', r"""python3 - <<'PY'
from pathlib import Path
src = Path('/opt/dbt-task/solve.sh').read_text()
body = src.split('# Model 1:', 1)[1].split('# Run all models', 1)[0]
script = '#!/bin/bash\nset -euo pipefail\ncd /app/dbt_models_duckdb\nmkdir -p models/marts/incremental\n# Model 1:' + body
Path('/tmp/write_models.sh').write_text(script)
PY
bash /tmp/write_models.sh
python3 - <<'PY'
from pathlib import Path
inc = Path('/app/dbt_models_duckdb/models/marts/incremental/incremental_daily_sales.sql')
txt = inc.read_text()
txt = txt.replace('"-1 * cast(coalesce(ls.p95_latency_days, 7) + 2 as integer)"', '"-5"')
inc.write_text(txt)
dss = Path('/app/dbt_models_duckdb/models/marts/incremental/daily_sales_summary.sql')
dss.write_text(dss.read_text().replace('where q.quality_score >= 75', 'where q.quality_score >= 80'))
PY
cat > /app/dbt_models_duckdb/models/marts/incremental/schema.yml <<'EOF'
version: 2
models:
  - name: order_version_history
    columns:
      - name: order_id
        tests: [not_null]
  - name: incremental_daily_sales
    columns:
      - name: order_id
        tests: [not_null, unique]
  - name: daily_sales_summary
    columns:
      - name: order_date
        tests: [not_null, unique]
EOF
"""),
                ('004', r"""dbt build --profiles-dir . --select path:models/marts/incremental
python3 - <<'PY'
import duckdb
conn = duckdb.connect('/app/database/retail.duckdb', read_only=True)
r1 = conn.execute("SELECT count(*), min(UNIT_PRICE), max(UNIT_PRICE) FROM PRODUCT.PRICE_HISTORY").fetchone()
r2 = conn.execute("SELECT count(*) FROM main.dim_web_page_views").fetchone()
r3 = conn.execute("SELECT count(*) FROM main.dim_web_events_v2").fetchone()
r4 = conn.execute("SELECT count(*) FROM ORDERS.ORDER_STATUS_HISTORY").fetchone()
r5 = conn.execute("SELECT count(*) FROM main.fct_sales").fetchone()
r6 = conn.execute("SELECT count(*), round(sum(total_revenue), 2) FROM main_incremental_analytics.daily_sales_summary").fetchone()
print('b1_reconcile:', r1, r2, r3, r4, r5, r6)
conn.close()
PY
dbt build --profiles-dir . --select path:models/marts/incremental
python3 -c "import duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close()"
"""),
                ('005', r"""set +e
pytest -q /opt/dbt-task/tests/test_outputs.py > /tmp/pytest.out 2>&1
rc=$?
echo "$rc" > /tmp/pytest.rc
tail -n 20 /tmp/pytest.out
python3 -c "import os, duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close(); print('b1_final_db_bytes:', os.path.getsize('/app/database/retail.duckdb'))"
exit "$rc"
"""),
            ],
            # Branch 2: Iterative Variant B (alternate waterfall latency cutoffs + provisional_flag < 85)
            [
                ('003', r"""python3 - <<'PY'
from pathlib import Path
src = Path('/opt/dbt-task/solve.sh').read_text()
body = src.split('# Model 1:', 1)[1].split('# Run all models', 1)[0]
script = '#!/bin/bash\nset -euo pipefail\ncd /app/dbt_models_duckdb\nmkdir -p models/marts/incremental\n# Model 1:' + body
Path('/tmp/write_models.sh').write_text(script)
PY
bash /tmp/write_models.sh
python3 - <<'PY'
from pathlib import Path
wf = Path('/app/dbt_models_duckdb/models/marts/incremental/revenue_reconciliation_waterfall.sql')
txt = wf.read_text()
txt = txt.replace('arrival_latency_days <= 1', 'arrival_latency_days <= 2')
txt = txt.replace('arrival_latency_days > 1 and arrival_latency_days <= 2', 'arrival_latency_days > 2 and arrival_latency_days <= 5')
txt = txt.replace('arrival_latency_days > 2 and arrival_latency_days <= 7', 'arrival_latency_days > 5 and arrival_latency_days <= 10')
txt = txt.replace('arrival_latency_days > 7', 'arrival_latency_days > 10')
wf.write_text(txt)
dss = Path('/app/dbt_models_duckdb/models/marts/incremental/daily_sales_summary.sql')
dss.write_text(dss.read_text().replace('l.completeness_pct < 90', 'l.completeness_pct < 85'))
PY
cat > /app/dbt_models_duckdb/models/marts/incremental/schema.yml <<'EOF'
version: 2
models:
  - name: order_version_history
    columns:
      - name: order_id
        tests: [not_null]
  - name: incremental_daily_sales
    columns:
      - name: order_id
        tests: [not_null, unique]
  - name: daily_sales_summary
    columns:
      - name: order_date
        tests: [not_null, unique]
EOF
"""),
                ('004', r"""dbt build --profiles-dir . --select path:models/marts/incremental
python3 - <<'PY'
import duckdb
conn = duckdb.connect('/app/database/retail.duckdb', read_only=True)
r1 = conn.execute("SELECT count(*), count(distinct PRODUCT_ID) FROM PRODUCT.PRICE_HISTORY").fetchone()
r2 = conn.execute("SELECT count(*) FROM RAW_SAP.BKPF").fetchone()
r3 = conn.execute("SELECT count(*) FROM RAW_SAP.BSEG").fetchone()
r4 = conn.execute("SELECT count(*) FROM FINANCE.CUSTOMER_INVOICE_LINES").fetchone()
r5 = conn.execute("SELECT count(*) FROM FINANCE.TAX_TRANSACTIONS").fetchone()
r6 = conn.execute("SELECT count(*), round(sum(settled_revenue), 2) FROM main_incremental_analytics.revenue_reconciliation_waterfall").fetchone()
print('b2_reconcile:', r1, r2, r3, r4, r5, r6)
conn.close()
PY
dbt build --profiles-dir . --select path:models/marts/incremental
python3 -c "import duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close()"
"""),
                ('005', r"""set +e
pytest -q /opt/dbt-task/tests/test_outputs.py > /tmp/pytest.out 2>&1
rc=$?
echo "$rc" > /tmp/pytest.rc
tail -n 20 /tmp/pytest.out
python3 -c "import os, duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close(); print('b2_final_db_bytes:', os.path.getsize('/app/database/retail.duckdb'))"
exit "$rc"
"""),
            ],
            # Branch 3: Iterative Variant C (keep test orders + 20pt quality penalty)
            [
                ('003', r"""python3 - <<'PY'
from pathlib import Path
src = Path('/opt/dbt-task/solve.sh').read_text()
body = src.split('# Model 1:', 1)[1].split('# Run all models', 1)[0]
script = '#!/bin/bash\nset -euo pipefail\ncd /app/dbt_models_duckdb\nmkdir -p models/marts/incremental\n# Model 1:' + body
Path('/tmp/write_models.sh').write_text(script)
PY
bash /tmp/write_models.sh
python3 - <<'PY'
from pathlib import Path
ovh = Path('/app/dbt_models_duckdb/models/marts/incremental/order_version_history.sql')
ovh.write_text(ovh.read_text().replace('where TEST_ORDER_FLAG is null or TEST_ORDER_FLAG = 0', '-- include test orders'))
dq = Path('/app/dbt_models_duckdb/models/marts/incremental/order_data_quality.sql')
dq.write_text(dq.read_text().replace('25 * issue_count', '20 * issue_count'))
PY
cat > /app/dbt_models_duckdb/models/marts/incremental/schema.yml <<'EOF'
version: 2
models:
  - name: order_version_history
    columns:
      - name: order_id
        tests: [not_null]
  - name: incremental_daily_sales
    columns:
      - name: order_id
        tests: [not_null, unique]
  - name: daily_sales_summary
    columns:
      - name: order_date
        tests: [not_null, unique]
EOF
"""),
                ('004', r"""dbt build --profiles-dir . --select path:models/marts/incremental
python3 - <<'PY'
import duckdb
conn = duckdb.connect('/app/database/retail.duckdb', read_only=True)
r1 = conn.execute("SELECT count(*) FROM PRODUCT.PRICE_HISTORY").fetchone()
r2 = conn.execute("SELECT count(*) FROM AUDIT.AUDIT_LOGS").fetchone()
r3 = conn.execute("SELECT count(*) FROM main.dim_exchange_rates").fetchone()
r4 = conn.execute("SELECT count(*) FROM RAW_SAP.BSET").fetchone()
r5 = conn.execute("SELECT count(*) FROM DIGITAL.WEB_PAGE_VIEWS").fetchone()
r6 = conn.execute("SELECT count(*), round(avg(quality_score), 2) FROM main_incremental_analytics.order_data_quality").fetchone()
print('b3_reconcile:', r1, r2, r3, r4, r5, r6)
conn.close()
PY
dbt build --profiles-dir . --select path:models/marts/incremental
python3 -c "import duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close()"
"""),
                ('005', r"""set +e
pytest -q /opt/dbt-task/tests/test_outputs.py > /tmp/pytest.out 2>&1
rc=$?
echo "$rc" > /tmp/pytest.rc
tail -n 20 /tmp/pytest.out
python3 -c "import os, duckdb; c=duckdb.connect('/app/database/retail.duckdb'); c.execute('CHECKPOINT;'); c.close(); print('b3_final_db_bytes:', os.path.getsize('/app/database/retail.duckdb'))"
exit "$rc"
"""),
            ],
        ],
        'verify_sh': r"""#!/usr/bin/env bash
set -euo pipefail
OUT="${1:-/run/idax-verify.json}"
cd /app/dbt_models_duckdb
set +e
dbt test --profiles-dir . --select path:models/marts/incremental > /tmp/dbt_test.out 2>&1
DBT_TEST_RC=$?
set -e
python3 - "$OUT" "$DBT_TEST_RC" <<'PY'
import json, re, sys
from pathlib import Path
import duckdb

out_path = Path(sys.argv[1])
dbt_test_rc = int(sys.argv[2])
pytest_rc = int(Path('/tmp/pytest.rc').read_text().strip()) if Path('/tmp/pytest.rc').exists() else -1
pytest_txt = Path('/tmp/pytest.out').read_text(errors='replace') if Path('/tmp/pytest.out').exists() else ''
m_pass = re.search(r'(\d+)\s+passed', pytest_txt)
m_fail = re.search(r'(\d+)\s+failed', pytest_txt)
m_err = re.search(r'(\d+)\s+error', pytest_txt)

conn = duckdb.connect('/app/database/retail.duckdb', read_only=True)
ovh = conn.execute("SELECT count(*), count(distinct order_id), round(sum(grand_total), 2) FROM main_incremental_analytics.order_version_history").fetchone()
ids = conn.execute("SELECT count(*), round(sum(grand_total), 2) FROM main_incremental_analytics.incremental_daily_sales").fetchone()
dss = conn.execute("SELECT count(*), coalesce(sum(total_orders), 0), round(coalesce(sum(total_revenue), 0), 2) FROM main_incremental_analytics.daily_sales_summary").fetchone()
wf = conn.execute("SELECT count(*), round(coalesce(sum(settled_revenue), 0), 2) FROM main_incremental_analytics.revenue_reconciliation_waterfall").fetchone()
dq = conn.execute("SELECT count(*), round(avg(quality_score), 4) FROM main_incremental_analytics.order_data_quality").fetchone()
conn.close()

payload = {
    'task': 'dbt-incremental-late-arriving-sales',
    'dbt_test_rc': dbt_test_rc,
    'pytest_rc': pytest_rc,
    'pytest_passed': int(m_pass.group(1)) if m_pass else 0,
    'pytest_failed': int(m_fail.group(1)) if m_fail else 0,
    'pytest_errors': int(m_err.group(1)) if m_err else 0,
    'ovh_rows': int(ovh[0]),
    'ovh_distinct_orders': int(ovh[1]),
    'ovh_sum_grand_total': float(ovh[2]),
    'ids_rows': int(ids[0]),
    'ids_sum_grand_total': float(ids[1]),
    'dss_rows': int(dss[0]),
    'dss_sum_orders': int(dss[1]),
    'dss_sum_revenue': float(dss[2]),
    'wf_rows': int(wf[0]),
    'wf_sum_settled_revenue': float(wf[1]),
    'dq_rows': int(dq[0]),
    'dq_avg_score': float(dq[1]),
}
out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
""",
    },
}


def prepare_one(task_id: str, push_image: bool = False):
    if task_id not in RECIPES:
        raise KeyError(f'Unknown task_id: {task_id}; known: {sorted(RECIPES)}')
    cfg = RECIPES[task_id]
    task_dir = pe.PILOT_ROOT / 'tasks' / task_id
    task_dir.mkdir(parents=True, exist_ok=True)

    archive_dir = None
    total_archive_steps = 0
    if cfg.get('archive'):
        archive_dir, steps, oci, run_meta = load_archive_steps(cfg['archive'])
        total_archive_steps = len(steps)
        p_start, p_end = cfg['prefix_range']
        s_start, s_end = cfg['suffix_range']
        prefix_rows = [(f'{i:03d}', steps[i]['command']) for i in range(p_start, p_end)]
        suffix_rows = [(f'{i:03d}', steps[i]['command']) for i in range(s_start, s_end)]
        if cfg.get('extra_suffix_steps'):
            for sid, cmd in cfg['extra_suffix_steps']:
                suffix_rows.append((sid, cmd))
        rewrites = cfg.get('command_rewrites', {})
        prefix_rows = [(sid, rewrites.get(sid, cmd)) for sid, cmd in prefix_rows]
        suffix_rows = [(sid, rewrites.get(sid, cmd)) for sid, cmd in suffix_rows]
        suffix_lists = [suffix_rows for _ in range(4)]
    else:
        prefix_rows = list(cfg['custom_prefix'])
        suffix_lists = [list(s) for s in cfg['custom_suffixes']]
        assert len(suffix_lists) == 4, 'custom_suffixes must contain 4 branch lists'

    write_actions_tsv(task_dir / 'segments/prefix/actions.tsv', prefix_rows)
    for b in range(4):
        write_actions_tsv(task_dir / f'segments/suffix_{b}/actions.tsv', suffix_lists[b])

    verify_path = task_dir / 'verify.sh'
    verify_path.write_text(cfg['verify_sh'])
    verify_path.chmod(0o755)
    subprocess.run(['bash', '-n', str(verify_path)], check=True)
    # Also syntax-check embedded Python heredoc if present
    vtxt = cfg['verify_sh']
    if "<<'PY'\n" in vtxt and '\nPY\n' in vtxt:
        py_src = vtxt.split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
        compile(py_src, f'{task_id}/verify.sh', 'exec')

    input_link = task_dir / 'input-bundle.tar'
    if archive_dir and cfg.get('needs_input_bundle') and (archive_dir / 'input-bundle.tar').is_file():
        if input_link.exists() or input_link.is_symlink():
            input_link.unlink()
        input_link.symlink_to(archive_dir / 'input-bundle.tar')

    task_json = {
        'task_id': task_id,
        'archive_dir': str(archive_dir) if archive_dir else None,
        'source_image': cfg['source_image'],
        'image': cfg['target_image'],
        'workdir': cfg['workdir'],
        'cpus': cfg['cpus'],
        'memory_mib': cfg['memory_mib'],
        'step_timeout_s': cfg['step_timeout_s'],
        'prefix_steps': [sid for sid, _ in prefix_rows],
        'suffix_steps': [sid for sid, _ in suffix_lists[0]],
        'total_archive_steps': total_archive_steps or (len(prefix_rows) + len(suffix_lists[0])),
        'has_input_bundle': input_link.exists(),
        'env': cfg.get('env', {}),
        'prefix_env': cfg.get('prefix_env', {}),
        'suffix_env': cfg.get('suffix_env', {}),
    }
    if cfg.get('cow_probe_file'):
        task_json['cow_probe_file'] = cfg['cow_probe_file']
        task_json['cow_probe_samples'] = cfg.get('cow_probe_samples', 2048)
    (task_dir / 'task.json').write_text(json.dumps(task_json, indent=2) + '\n')
    print(f'Prepared task directory: {task_dir} (prefix={len(prefix_rows)} steps, suffix={len(suffix_lists[0])} steps)', flush=True)

    if push_image and cfg.get('source_image'):
        push_image_with_regctl(cfg['source_image'], cfg['target_image'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True)
    parser.add_argument('--push-image', action='store_true')
    args = parser.parse_args()
    prepare_one(args.task, push_image=args.push_image)


if __name__ == '__main__':
    main()
