#!/usr/bin/env bash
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
