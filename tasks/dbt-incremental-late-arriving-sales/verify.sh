#!/usr/bin/env bash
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
