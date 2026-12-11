#!/usr/bin/env python3
"""Aggregate Batch 1 pilot_eval runs into workload_pilot/results/batch1_summary.csv."""
import csv
import json
from pathlib import Path

PILOT_ROOT = Path('/home/rashen/work/workload_pilot')
RUNS_DIR = PILOT_ROOT / 'results/runs'
OUT_CSV = PILOT_ROOT / 'results/batch1_summary.csv'

TASK_ORDER = [
    ('reshard-c4-data', '类 3（大规模数据重分片/IO）'),
    ('large-scale-text-editing', '类 3（预期负对照/私有内存编辑）'),
    ('hf-model-inference', '类 3（运行期大权重落地+mmap推理）'),
    ('build-cython-ext', '类 2（长轨迹编译+Cython .so）'),
    ('count-dataset-tokens', '类 3（运行期pip+HF数据/Tokenizer）'),
    ('mozilla__pdf.js-20957', '类 2（Node海量node_modules+测试）'),
    ('apache__logging-log4j2', '类 2（JVM SDKMAN+Maven多模块编译）'),
]


def pct(obd, idax):
    if not obd:
        return 0.0
    return round((idax - obd) / obd * 100.0, 2)


def classify(host_pct, fc_peak_pct, fc_end_pct, cgroup_pct, wall_pct):
    # Honest, rule-based screening tier
    if host_pct <= -15.0 and fc_end_pct <= -40.0 and cgroup_pct <= -15.0:
        return 'S (强推荐)'
    if (host_pct <= -12.0 and fc_end_pct <= -40.0) or (host_pct <= -15.0 and wall_pct <= 10.0):
        return 'A (推荐入选)'
    if fc_end_pct <= -35.0 and host_pct <= -3.0:
        return 'B (缓存收益显著/总RAM受限)'
    if abs(host_pct) < 3.0 and abs(fc_peak_pct) < 3.0:
        return 'Neg-Ctrl (预期负对照验证)'
    return 'C (边缘/待观察)'


def main():
    rows = []
    for task_id, category in TASK_ORDER:
        matches = sorted(RUNS_DIR.glob(f'{task_id}-*'))
        passed_runs = []
        for d in matches:
            rf = d / 'result.json'
            if rf.is_file():
                data = json.loads(rf.read_text())
                if data.get('passed'):
                    passed_runs.append((d, data))
        if not passed_runs:
            rows.append({'task_id': task_id, 'category': category, 'status': 'MISSING'})
            continue
        run_dir, data = passed_runs[-1]
        by_mode = {s['mode']: s for s in data['summaries']}
        obd, idax = by_mode['overlaybd'], by_mode['idax']

        obd_fc_end = obd['stages_mib']['tasks-complete']['file_cache_pfn']
        idax_fc_end = idax['stages_mib']['tasks-complete']['file_cache_pfn']
        obd_host_fr = obd['stages_mib']['fork-ready']['host_pfn']
        idax_host_fr = idax['stages_mib']['fork-ready']['host_pfn']

        host_pct = pct(obd['host_pfn_union_mib'], idax['host_pfn_union_mib'])
        fc_peak_pct = pct(obd['file_cache_pfn_union_mib'], idax['file_cache_pfn_union_mib'])
        fc_end_pct = pct(obd_fc_end, idax_fc_end)
        cgroup_pct = pct(obd['cgroup_peak_mib'], idax['cgroup_peak_mib'])
        int_pct = pct(obd['cgroup_integral_gib_s'], idax['cgroup_integral_gib_s'])
        wall_pct = pct(obd['tool_wall_s'], idax['tool_wall_s'])

        gates_ok = (
            obd['o_direct_ok'] and idax['o_direct_ok']
            and obd['cleanup_zero_residue'] and idax['cleanup_zero_residue']
            and data.get('equivalence', {}).get('tool_exit_codes_equal', False)
            and data.get('equivalence', {}).get('verify_equal', False)
        )
        rows.append({
            'task_id': task_id,
            'category': category,
            'status': 'PASS' if (data['passed'] and gates_ok) else 'FAIL',
            'run_dir': run_dir.name,
            'memory_mib': data['task_config']['memory_mib'],
            'obd_host_pfn_mib': obd['host_pfn_union_mib'],
            'idax_host_pfn_mib': idax['host_pfn_union_mib'],
            'host_pfn_delta_pct': host_pct,
            'obd_fork_ready_host_pfn_mib': obd_host_fr,
            'idax_fork_ready_host_pfn_mib': idax_host_fr,
            'obd_file_cache_peak_mib': obd['file_cache_pfn_union_mib'],
            'idax_file_cache_peak_mib': idax['file_cache_pfn_union_mib'],
            'file_cache_peak_delta_pct': fc_peak_pct,
            'obd_file_cache_end_mib': obd_fc_end,
            'idax_file_cache_end_mib': idax_fc_end,
            'file_cache_end_delta_pct': fc_end_pct,
            'obd_cgroup_peak_mib': obd['cgroup_peak_mib'],
            'idax_cgroup_peak_mib': idax['cgroup_peak_mib'],
            'cgroup_peak_delta_pct': cgroup_pct,
            'obd_integral_gib_s': obd['cgroup_integral_gib_s'],
            'idax_integral_gib_s': idax['cgroup_integral_gib_s'],
            'integral_delta_pct': int_pct,
            'obd_fork_ms': obd['fork_ms'],
            'idax_fork_ms': idax['fork_ms'],
            'obd_tool_wall_s': obd['tool_wall_s'],
            'idax_tool_wall_s': idax['tool_wall_s'],
            'tool_wall_delta_pct': wall_pct,
            'gates': 'ALL_PASS' if gates_ok else 'FAIL',
            'tier': classify(host_pct, fc_peak_pct, fc_end_pct, cgroup_pct, wall_pct),
        })

    fields = list(rows[0].keys())
    with OUT_CSV.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f'Wrote {OUT_CSV} ({len(rows)} tasks)')
    print(OUT_CSV.read_text())


if __name__ == '__main__':
    main()
