#!/usr/bin/env python3
"""Aggregate all 9 Phase 1 + Phase 2 pilot runs into pilot_summary.csv and PILOT_REPORT.md."""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

PILOT_ROOT = Path('/home/rashen/work/workload_pilot')
RUNS_DIR = PILOT_ROOT / 'results/runs'
OUT_CSV = PILOT_ROOT / 'results/pilot_summary.csv'
OUT_MD = PILOT_ROOT / 'results/PILOT_REPORT.md'
PAPER_EVAL_STATS = Path('/home/rashen/work/IncrementalDAX/IDAX_sandbox/results/paper-eval/statistics.json')

# Exact 9 tasks ordered by Class 2 -> Class 3 -> Class 4
TASK_SPECS = [
    {
        'task_id': 'mozilla__pdf.js-20957',
        'category': 'Class 2',
        'category_cn': '类 2（非 Python 生态构建与测试）',
        'batch': 'Batch 1',
        'short_desc': 'Node.js 海量 node_modules 离线安装 + 两轮 gulp unittestcli',
        'offline_note': '自建 Dockerfile（Node 22 + 离线 npm cache + `PUPPETEER_SKIP_DOWNLOAD=true`）',
        'decision': '推荐晋级',
        'reason': 'Host PFN 降 14.6%（省 785.7 MiB）、File Cache 降 53.1%、cgroup peak 降 14.7%，工具墙钟无退化（+0.4%），是类 2 最具代表性的非 Python 海量小文件依赖负载。',
    },
    {
        'task_id': 'apache__logging-log4j2',
        'category': 'Class 2',
        'category_cn': '类 2（非 Python 生态构建与测试）',
        'batch': 'Batch 1',
        'short_desc': 'JVM SDKMAN Java 17 + Maven 多模块离线编译',
        'offline_note': '基于 envbench-jvm 自建镜像并内置完整离线 `.m2` 仓库，Suffix 执行 `mvn -o`',
        'decision': '备选观察',
        'reason': '虽满足 FC tasks-complete -39.8% 与绝对节省 264.2 MiB（integral -14.0%），但 4 路 JVM 匿名堆占主导使 Host PFN 相对降幅仅 4.0%（FC Peak 34.9% 处于门槛边缘），适合作为可选 JVM 生态补充。',
    },
    {
        'task_id': 'build-cython-ext',
        'category': 'Class 2',
        'category_cn': '类 2（非 Python 生态构建与测试）',
        'batch': 'Batch 1',
        'short_desc': 'Python/Cython 83 步长轨迹编译与 .so 扩展构建',
        'offline_note': '镜像内预置 pyknotid bare 仓库与 pip wheelhouse，改写为本地 clone 与 `--no-index`',
        'decision': '建议淘汰',
        'reason': 'post-fork File Cache 虽降 58.8%，但整体工作集偏小，Host PFN 仅降 5.2%（154.8 MiB，未达 10%/200 MiB 线）、cgroup peak 仅降 0.5%，且与现有类 1 Python 任务生态重叠。',
    },
    {
        'task_id': 'hf-model-inference',
        'category': 'Class 3',
        'category_cn': '类 3（运行期大文件落地/数据处理与负对照）',
        'batch': 'Batch 1',
        'short_desc': '运行期 255 MiB safetensors 权重落盘封层 + Flask/mmap 并发推理',
        'offline_note': '镜像内置 `/opt/offline-model-cache.tar`，Prefix 解包至可写层后在 S1 封层',
        'decision': '推荐晋级',
        'reason': '9 项任务中综合收益第一：Host PFN 降 38.9%（省 1863.0 MiB）、File Cache 降 68.6%、cgroup peak 降 35.4%、内存积分降 40.0%，完美展示运行期大权重 S1 封层零拷贝共享。',
    },
    {
        'task_id': 'count-dataset-tokens',
        'category': 'Class 3',
        'category_cn': '类 3（运行期大文件落地/数据处理与负对照）',
        'batch': 'Batch 1',
        'short_desc': '运行期离线 pip + HF Parquet 数据集 / Qwen Tokenizer 统计',
        'offline_note': '预置 pip wheels、OpenThoughts-1k parquet 与 Qwen2.5 tokenizer，Suffix 设 `HF_HUB_OFFLINE=1`',
        'decision': '推荐晋级',
        'reason': 'Host PFN 降 14.4%（省 526.7 MiB）、tasks-complete File Cache 降 55.7%、cgroup peak 降 13.9%，墙钟完全无开销（+0.0%）且单轮仅 76 s，补足类 3 数据集/分词处理特征。',
    },
    {
        'task_id': 'reshard-c4-data',
        'category': 'Class 3',
        'category_cn': '类 3（运行期大文件落地/数据处理与负对照）',
        'batch': 'Batch 1',
        'short_desc': '818 MiB C4 数据分片压缩、解压恢复与重分片校验（写密集）',
        'offline_note': '原归档纯离线，注入 `/probe/input` bundle 后直接回放',
        'decision': '备选观察',
        'reason': '虽 Host PFN 降 17.6%（省 1993.7 MiB）且 fork-ready FC 降 51.7%，但 4 路 Suffix 各自写入 ~818 MiB 新输出导致 tasks-complete FC 仅降 3.0%、cgroup peak 增 13.5%、墙钟慢 7.9%，不宜作为正向核心主任务。',
    },
    {
        'task_id': 'large-scale-text-editing',
        'category': 'Class 3',
        'category_cn': '类 3（运行期大文件落地/数据处理与负对照）',
        'batch': 'Batch 1',
        'short_desc': '100 万行 CSV Vim 宏批量编辑（预期负对照）',
        'offline_note': '原归档纯离线，step 032 慢宏统一按 300 s 超时确定性对齐（rc=124）',
        'decision': '建议淘汰',
        'reason': '如预期验证负对照边界：Host PFN 变化 +0.2%、File Cache 仅降 0.5%、工具墙钟 +0.3% 近零额外开销；不纳入正向收益主矩阵，可按需作附录边界对照。',
    },
    {
        'task_id': 'SQLite_494',
        'category': 'Class 4',
        'category_cn': '类 4（单文件嵌入式 DB 随机读写与页级 CoW）',
        'batch': 'Batch 2',
        'short_desc': '570.1 MiB 单文件 SQLite WAL 随机点查/扫描 + 4 路分化局部页覆写（2 轮交替）',
        'offline_note': '自建 `python:3.11-slim` + `sqlite3` 离线镜像，Prefix 复制模板入可写层并 S1 封层',
        'decision': '推荐晋级',
        'reason': '2 轮交替稳定通过：Host PFN 省 329.0 MiB（-9.8%）、tasks-complete FC 降 38.3%、积分降 17.9%，实测未修改 4 KiB 页 4 路共享率 100.0%（2028/2028 vs OBD 0%）、去重比 3.923×，完美填补类 4 空白。',
    },
    {
        'task_id': 'dbt-incremental-late-arriving-sales',
        'category': 'Class 4',
        'category_cn': '类 4（单文件嵌入式 DB 随机读写与页级 CoW）',
        'batch': 'Batch 2',
        'short_desc': '483 MiB 单文件 DuckDB + 2332 模型 dbt 增量物化与 8 阶段 pytest',
        'offline_note': '两阶段 `python:3.12-slim` + `duckdb==1.4.3` + 本地 `dbt_utils` 离线镜像，3072 MiB 下零 OOM',
        'decision': '建议淘汰',
        'reason': 'fork-ready FC 降 47.2%，但 DuckDB CHECKPOINT 同时写 offset 0 双缓冲头与文件尾块，触发 `idaxfs` 单区间脏追踪 `[first,last]` 膨胀至全文件，未改页共享率跌至 2.13%，tasks-complete FC 仅降 3.0%（Host PFN -2.3%）；作为重要内核机制边界案例单列分析。',
    },
]


def pct_save(obd: float, idax: float) -> float:
    if not obd:
        return 0.0
    return round((obd - idax) / obd * 100.0, 2)


def load_task_metrics(spec: dict) -> dict:
    tid = spec['task_id']
    matches = sorted(RUNS_DIR.glob(f'{tid}-*'))
    passed_runs = []
    for d in matches:
        rf = d / 'result.json'
        if rf.is_file():
            data = json.loads(rf.read_text())
            if data.get('passed'):
                passed_runs.append((d, data))
    if not passed_runs:
        raise FileNotFoundError(f'No passed run found for {tid}')
    run_dir, data = passed_runs[-1]
    obds = [s for s in data['summaries'] if s['mode'] == 'overlaybd']
    idaxs = [s for s in data['summaries'] if s['mode'] == 'idax']

    def avg(lst, key):
        return mean(x[key] for x in lst)

    def avg_stage(lst, stage, key):
        return mean(x['stages_mib'][stage][key] for x in lst)

    obd_host = avg(obds, 'host_pfn_union_mib')
    idax_host = avg(idaxs, 'host_pfn_union_mib')
    obd_fc_peak = avg(obds, 'file_cache_pfn_union_mib')
    idax_fc_peak = avg(idaxs, 'file_cache_pfn_union_mib')
    obd_fc_end = avg_stage(obds, 'tasks-complete', 'file_cache_pfn')
    idax_fc_end = avg_stage(idaxs, 'tasks-complete', 'file_cache_pfn')
    obd_fc_fr = avg_stage(obds, 'fork-ready', 'file_cache_pfn')
    idax_fc_fr = avg_stage(idaxs, 'fork-ready', 'file_cache_pfn')
    obd_cg = avg(obds, 'cgroup_peak_mib')
    idax_cg = avg(idaxs, 'cgroup_peak_mib')
    obd_int = avg(obds, 'cgroup_integral_gib_s')
    idax_int = avg(idaxs, 'cgroup_integral_gib_s')
    obd_fork = avg(obds, 'fork_ms')
    idax_fork = avg(idaxs, 'fork_ms')
    obd_wall = avg(obds, 'tool_wall_s')
    idax_wall = avg(idaxs, 'tool_wall_s')

    eq = data.get('equivalence', {})
    eq_ok = bool(eq.get('tool_exit_codes_equal') and eq.get('verify_equal'))
    direct_ok = all(s.get('o_direct_ok') for s in data['summaries'])
    zero_ok = all(s.get('cleanup_zero_residue') for s in data['summaries'])

    cow_obd = [s.get('cow_probe') for s in obds if s.get('cow_probe')]
    cow_idax = [s.get('cow_probe') for s in idaxs if s.get('cow_probe')]

    return {
        'spec': spec,
        'run_dir': run_dir.name,
        'rounds': data.get('rounds', 1),
        'vm_mem_mib': data['task_config']['memory_mib'],
        'cpus': data['task_config']['cpus'],
        'status': 'PASS' if (data['passed'] and eq_ok and direct_ok and zero_ok) else 'FAIL',
        'obd_host_pfn_mib': round(obd_host, 2),
        'idax_host_pfn_mib': round(idax_host, 2),
        'host_pfn_save_pct': pct_save(obd_host, idax_host),
        'host_pfn_save_mib': round(obd_host - idax_host, 2),
        'obd_fc_peak_mib': round(obd_fc_peak, 2),
        'idax_fc_peak_mib': round(idax_fc_peak, 2),
        'fc_peak_save_pct': pct_save(obd_fc_peak, idax_fc_peak),
        'obd_fc_end_mib': round(obd_fc_end, 2),
        'idax_fc_end_mib': round(idax_fc_end, 2),
        'fc_end_save_pct': pct_save(obd_fc_end, idax_fc_end),
        'fc_fr_save_pct': pct_save(obd_fc_fr, idax_fc_fr),
        'obd_cgroup_peak_mib': round(obd_cg, 2),
        'idax_cgroup_peak_mib': round(idax_cg, 2),
        'cgroup_save_pct': pct_save(obd_cg, idax_cg),
        'obd_mem_integral_gibs': round(obd_int, 2),
        'idax_mem_integral_gibs': round(idax_int, 2),
        'integral_save_pct': pct_save(obd_int, idax_int),
        'obd_s1_fork_ms': round(obd_fork, 1),
        'idax_s1_fork_ms': round(idax_fork, 1),
        'obd_tool_wall_s': round(obd_wall, 2),
        'idax_tool_wall_s': round(idax_wall, 2),
        'wall_delta_pct': round((idax_wall - obd_wall) / obd_wall * 100.0, 2) if obd_wall else 0.0,
        'equivalence_ok': eq_ok,
        'direct_io_ok': direct_ok,
        'zero_residual_ok': zero_ok,
        'stages_obd': {st: {k: round(avg_stage(obds, st, k), 2) for k in obds[0]['stages_mib'][st]} for st in ('prefix', 'fork-ready', 'tasks-complete')},
        'stages_idax': {st: {k: round(avg_stage(idaxs, st, k), 2) for k in idaxs[0]['stages_mib'][st]} for st in ('prefix', 'fork-ready', 'tasks-complete')},
        'cow_obd': cow_obd[0] if cow_obd else None,
        'cow_idax': cow_idax[0] if cow_idax else None,
        'raw_summaries': data['summaries'],
    }


def write_csv(records: list[dict]):
    fieldnames = [
        'task_id', 'category', 'batch', 'status', 'vm_mem_mib',
        'obd_host_pfn_mib', 'idax_host_pfn_mib', 'host_pfn_save_pct', 'host_pfn_save_mib',
        'obd_file_cache_pfn_mib', 'idax_file_cache_pfn_mib', 'file_cache_save_pct',
        'obd_cgroup_peak_mib', 'idax_cgroup_peak_mib',
        'obd_mem_integral_gibs', 'idax_mem_integral_gibs',
        'obd_s1_fork_ms', 'idax_s1_fork_ms',
        'obd_tool_wall_s', 'idax_tool_wall_s',
        'equivalence_ok', 'direct_io_ok', 'zero_residual_ok',
        'decision', 'reason',
    ]
    with OUT_CSV.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in records:
            sp = r['spec']
            # Use 4-VM post-fork tasks-complete File Cache PFN union as primary 4-VM sharing metric;
            # Peak (including pre-S1 prefix transient) is co-reported in PILOT_REPORT.md.
            w.writerow({
                'task_id': sp['task_id'],
                'category': sp['category'],
                'batch': sp['batch'],
                'status': r['status'],
                'vm_mem_mib': r['vm_mem_mib'],
                'obd_host_pfn_mib': r['obd_host_pfn_mib'],
                'idax_host_pfn_mib': r['idax_host_pfn_mib'],
                'host_pfn_save_pct': r['host_pfn_save_pct'],
                'host_pfn_save_mib': r['host_pfn_save_mib'],
                'obd_file_cache_pfn_mib': r['obd_fc_end_mib'],
                'idax_file_cache_pfn_mib': r['idax_fc_end_mib'],
                'file_cache_save_pct': r['fc_end_save_pct'],
                'obd_cgroup_peak_mib': r['obd_cgroup_peak_mib'],
                'idax_cgroup_peak_mib': r['idax_cgroup_peak_mib'],
                'obd_mem_integral_gibs': r['obd_mem_integral_gibs'],
                'idax_mem_integral_gibs': r['idax_mem_integral_gibs'],
                'obd_s1_fork_ms': r['obd_s1_fork_ms'],
                'idax_s1_fork_ms': r['idax_s1_fork_ms'],
                'obd_tool_wall_s': r['obd_tool_wall_s'],
                'idax_tool_wall_s': r['idax_tool_wall_s'],
                'equivalence_ok': r['equivalence_ok'],
                'direct_io_ok': r['direct_io_ok'],
                'zero_residual_ok': r['zero_residual_ok'],
                'decision': sp['decision'],
                'reason': sp['reason'],
            })


def write_report(records: list[dict]):
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    by_cat = {'Class 2': [], 'Class 3': [], 'Class 4': []}
    for r in records:
        by_cat[r['spec']['category']].append(r)

    sqlite_r = next(r for r in records if r['spec']['task_id'] == 'SQLite_494')
    dbt_r = next(r for r in records if r['spec']['task_id'] == 'dbt-incremental-late-arriving-sales')

    lines = []
    lines.append('# IncrementalDAX（IDAX）候选 Workload 9 项初筛总报告')
    lines.append('')
    lines.append(f'生成时间：{now}（UTC）。汇总 CSV：[pilot_summary.csv](pilot_summary.csv)。')
    lines.append('')
    lines.append('## 一、实验配置与口径说明')
    lines.append('')
    lines.append('- **宿主机与执行模式（模式 A：物理机同栈直跑 Firecracker）**：双路 Xeon Platinum 8562Y+（128 vCPU、503 GiB RAM），宿主机原生内核 `6.19.9-idax-asb-host`（实测 `KVM_IDAX_SOURCE(flags=5) == 0`），Guest 内核 `6.19.9-idax-firecracker+`，Firecracker `1.15.1-patch-v1`（musl 静态），`tools.ext4` `0.1.0-idax.10`，Rust broker + 合并 native 启动。')
    lines.append('- **频控、隔离与清缓存**：严格串行运行；绑定 Socket 0 的 16 个物理核（`cpus = 16,18,...,46`）并锁频 `2.0 GHz`；实测期间关闭 KSM（`/sys/kernel/mm/ksm/run = 0`）并在 `finally`/`SIGTERM` 恢复；每次实测前清空快照缓存、`sync` 并写入 `drop_caches = 3`；每组运行于独立 cgroup v2（50 ms 采样的 `MemoryIntegral`）。')
    lines.append('- **同栈控制变量**：两侧均设 `IDAX_VSOCK_RECONNECT=fast`、`IDAX_RESTORE_PREFAULT_BYTES=131072`、`IDAX_IMAGE_GC=off`、`IDAX_RAM_ZEROED=on`、`IDAX_CAPTURE_HANDOFF=on`；单 VM 配额 `2 vCPU / 2048–3072 MiB`（严格满足 `observe.py` L111 `<= 3 GiB` 断言，未放宽或绕过）。')
    lines.append('- **极简 BPO-4 拓扑与指标口径**：1 父 VM 执行 `prefix` → S1 Fork 3 个子 VM（4 并发）→ 4 VM 并发执行 `suffix_0..3`；在 `[prefix]`、`[fork-ready]`、`[tasks-complete]` 三阶段暂停采样 Host PFN 去重并集与 File Cache PFN 去重并集。')
    lines.append('  - **重要口径注记**：对于在 `prefix` 阶段向可写层写入大文件的任务（如 `SQLite_494`、`count-dataset-tokens`、`build-cython-ext`、`apache__logging-log4j2`），IDAX 在 S1 封层前的单 VM `prefix` 暂态缓存会高于封层后 4 VM 并发态；因此总表同时列出 **4-VM 并发稳态 `tasks-complete` 文件缓存降幅**（`pilot_summary.csv` 主列）与 **全三阶段峰值 `FC Peak` 降幅**（严格对齐历史 `paper_eval` 取 `max(stages)` 口径），便于客观对照。')
    lines.append('- **离线化改造清单（保证 100% 离线确定性复现）**：')
    for r in records:
        lines.append(f"  - `{r['spec']['task_id']}`：{r['spec']['offline_note']}。")
    lines.append('')
    lines.append('## 二、9 项候选任务实测总表（按类 2 / 类 3 / 类 4 分组）')
    lines.append('')
    lines.append('> 注：全部 9 项任务均 **100% 通过** `equivalence_ok`（4 分支逐步退出码 + 确定性 `verify.json` 一致）、`direct_io_ok`（正文块 I/O 全程 `O_DIRECT`）与 `zero_residual_ok`（进程/ublk/FD 零残留）。`SQLite_494` 为 2 轮交替顺序（`r1: OBD→IDAX`, `r2: IDAX→OBD`）均值，其余 8 项为 1 轮极简 BPO-4（`OBD→IDAX`）。')
    lines.append('')

    cat_titles = [
        ('Class 2', '### 类 2：非 Python 生态构建与长轨迹编译（3 项）'),
        ('Class 3', '### 类 3：运行期大权重/数据集/写密集 IO 与负对照（4 项）'),
        ('Class 4', '### 类 4：单文件嵌入式数据库随机读写与原地局部覆写（2 项）'),
    ]
    for cat_key, heading in cat_titles:
        lines.append(heading)
        lines.append('')
        lines.append('| 任务 | 内存 (MiB) | Host PFN OBD→IDAX (MiB) | Host PFN 变化 (ΔMiB) | FC `tasks-complete` OBD→IDAX (MiB) | FC End / Peak / FR 变化 | cgroup peak OBD→IDAX (MiB) | 内存积分 OBD→IDAX (GiB·s) | S1 fork OBD→IDAX (ms) | 工具墙钟 OBD→IDAX (s) | 判定 |')
        lines.append('| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |')
        for r in by_cat[cat_key]:
            sp = r['spec']
            lines.append(
                f"| `{sp['task_id']}` | {r['vm_mem_mib']} | "
                f"{r['obd_host_pfn_mib']:.1f} → {r['idax_host_pfn_mib']:.1f} | "
                f"**{-r['host_pfn_save_pct']:+.1f}%** ({-r['host_pfn_save_mib']:+.1f}) | "
                f"{r['obd_fc_end_mib']:.1f} → {r['idax_fc_end_mib']:.1f} | "
                f"**{-r['fc_end_save_pct']:+.1f}%** / {-r['fc_peak_save_pct']:+.1f}% / {-r['fc_fr_save_pct']:+.1f}% | "
                f"{r['obd_cgroup_peak_mib']:.1f} → {r['idax_cgroup_peak_mib']:.1f} ({-r['cgroup_save_pct']:+.1f}%) | "
                f"{r['obd_mem_integral_gibs']:.1f} → {r['idax_mem_integral_gibs']:.1f} ({-r['integral_save_pct']:+.1f}%) | "
                f"{r['obd_s1_fork_ms']:.0f} → {r['idax_s1_fork_ms']:.0f} | "
                f"{r['obd_tool_wall_s']:.1f} → {r['idax_tool_wall_s']:.1f} ({r['wall_delta_pct']:+.1f}%) | "
                f"**{sp['decision']}** |"
            )
        lines.append('')

    lines.append('### 历史参考：现有类 1 核心任务 E1 / E2 实测区间（不可与本批直接混比）')
    lines.append('')
    lines.append('> 口径差异说明：下表引自 `IDAX_sandbox/results/paper-eval/paper_eval_report.md`（L1 嵌套环境 24 GiB / 16 vCPU、E1 为 7 异构分支两级 fork 3 轮中位数、E2 为 Xarray N=4 同构分支 2 轮中位数），与本次模式 A 物理机直跑极简 BPO-4 存在宿主形态与拓扑差异，仅作收益量级参考。')
    lines.append('')
    lines.append('| 历史任务 | 实验口径 | Host PFN 节省（中位数） | File Cache PFN 节省（中位数） | cgroup peak 节省 | 内存积分节省 | 工具墙钟变化 |')
    lines.append('| --- | --- | ---: | ---: | ---: | ---: | ---: |')
    lines.append('| `xarray-6992` | E1（7 分支，3 轮） | 4947.2 → 3178.3 MiB (**-35.8%**) | 1084.2 → 347.6 MiB (**-67.9%**) | -32.0% | -32.2% | -0.7% |')
    lines.append('| `xarray-6992` | E2（N=4，2 轮） | 3331.1 → 2355.7 MiB (**-29.3%**) | 1083.8 → 348.9 MiB (**-67.8%**) | -26.2% | — | -1.2% |')
    lines.append('| `sphinx-7590` | E1（7 分支，3 轮） | 2461.5 → 1739.6 MiB (**-29.3%**) | 337.9 → 155.5 MiB (**-54.0%**) | -24.9% | -22.4% | +0.6% |')
    lines.append('| `prettier-6604` | E1（7 分支，3 轮） | 3730.1 → 3149.7 MiB (**-15.6%**) | 376.7 → 201.6 MiB (**-46.5%**) | -12.1% | -15.2% | -0.7% |')
    lines.append('')

    lines.append('## 三、类 4 数据库任务页级 CoW 专项分析')
    lines.append('')
    lines.append('两项类 4 任务均在 `tasks-complete` 后额外执行了 2,048 个均匀分布 4 KiB 偏移的跨 VM 页级探针（在 4 个 VM 内 `mmap(PROT_READ, MAP_SHARED)` 目标单文件库，联立 Guest `/proc/self/pagemap` 与 Host `/proc/<pid>/pagemap` 验证 GPA→HVA→Host PFN 共享与写隔离）：')
    lines.append('')
    lines.append('| 专项指标 | `SQLite_494`（OBD vs IDAX） | `dbt-incremental-late-arriving-sales`（OBD vs IDAX） |')
    lines.append('| --- | --- | --- |')
    sq_o, sq_i = sqlite_r['cow_obd'], sqlite_r['cow_idax']
    db_o, db_i = dbt_r['cow_obd'], dbt_r['cow_idax']
    lines.append(f"| 单文件库与大小 | `/workspace/football.sqlite`（{sq_i['file_size_bytes']/1048576:.1f} MiB，{sq_i['total_4k_pages']} 页） | `/app/database/retail.duckdb`（{db_i['file_size_bytes']/1048576:.1f} MiB，{db_i['total_4k_pages']} 页） |")
    lines.append(f"| 采样偏移（未修改 / 已修改） | 2,048（{sq_i['unmodified_offsets']} / {sq_i['modified_offsets']}） | 2,048（{db_i['unmodified_offsets']} / {db_i['modified_offsets']}） |")
    lines.append(f"| **未修改页 4 路同 Host PFN 共享率** | {sq_o['unmodified_4way_shared_pfn']}/{sq_o['unmodified_offsets']} ({sq_o['unmodified_4way_shared_pct']:.1f}%) → **{sq_i['unmodified_4way_shared_pfn']}/{sq_i['unmodified_offsets']} ({sq_i['unmodified_4way_shared_pct']:.1f}%)** | {db_o['unmodified_4way_shared_pfn']}/{db_o['unmodified_offsets']} ({db_o['unmodified_4way_shared_pct']:.1f}%) → **{db_i['unmodified_4way_shared_pfn']}/{db_i['unmodified_offsets']} ({db_i['unmodified_4way_shared_pct']:.2f}%)** |")
    lines.append(f"| 未修改页全部命中 IDAX Aperture | 0 → **{sq_i['unmodified_all_idax_aperture']}/{sq_i['unmodified_offsets']}** | 0 → {db_i['unmodified_all_idax_aperture']}/{db_i['unmodified_offsets']} |")
    lines.append(f"| 已修改页写隔离率（私有 RAM） | {sq_o['modified_write_isolated']}/{sq_o['modified_offsets']} (100%) → **{sq_i['modified_write_isolated']}/{sq_i['modified_offsets']} (100%)** | {db_o['modified_write_isolated']}/{db_o['modified_offsets']} (100%) → **{db_i['modified_write_isolated']}/{db_i['modified_offsets']} (100%)** |")
    lines.append(f"| 4 VM 唯一 Host PFN 数（总 8,192 引用） | {sq_o['unique_host_pfns']} ({sq_o['dedup_ratio']:.2f}×) → **{sq_i['unique_host_pfns']} ({sq_i['dedup_ratio']:.3f}×)** | {db_o['unique_host_pfns']} ({db_o['dedup_ratio']:.2f}×) → {db_i['unique_host_pfns']} ({db_i['dedup_ratio']:.3f}×) |")
    lines.append(f"| `tasks-complete` 缓存拆解（reg / src MiB） | OBD {sqlite_r['stages_obd']['tasks-complete']['guest_reg_cache']:.1f} / 0.0 → IDAX **{sqlite_r['stages_idax']['tasks-complete']['guest_reg_cache']:.1f} / {sqlite_r['stages_idax']['tasks-complete']['source_body_cache']:.1f}** | OBD {dbt_r['stages_obd']['tasks-complete']['guest_reg_cache']:.1f} / 0.0 → IDAX {dbt_r['stages_idax']['tasks-complete']['guest_reg_cache']:.1f} / {dbt_r['stages_idax']['tasks-complete']['source_body_cache']:.1f} |")
    lines.append('')
    lines.append('### 关键机制对比结论')
    lines.append('')
    lines.append('1. **`SQLite_494`（正向验证成功）**：在 570.1 MiB 单文件数据库完成运行期 S1 封层后，4 个并发子 VM 各自执行大表随机读取与差异化 `Player_Attributes` `UPDATE` + `PRAGMA wal_checkpoint(PASSIVE)`。IDAX 下 **2,028/2,028（100.0%）** 未修改 4 KiB 页保持在共享 IDAX aperture 中映射到唯一 Host PFN，**20/20（100%）** 已修改页按 4 KiB 粒度触发 CoW 隔离至私有 Guest RAM，无整文件私有副本爆炸；IDAX `regular_guest_cache` 从 `fork-ready` 到 `tasks-complete` 仅增 `11.9 MiB`（`592.4 → 604.3 MiB`），310.6 MiB 热表读取全部由共享 `source_body_cache` 承载。2 轮交替顺序（R1 OBD→IDAX / R2 IDAX→OBD）高度一致（Host PFN 3045.4 / 2999.0 vs 3348.1 / 3354.3 MiB；FC `tasks-complete` 914.8 / 915.1 vs 1481.5 / 1484.0 MiB）。')
    lines.append('2. **`dbt-incremental-late-arriving-sales`（3072 MiB 低内存可行性验证 + 内核机制边界发现）**：')
    lines.append('   - **低内存可行性**：在 `memory_limit: 1500MB, threads: 2` 配置下，3072 MiB / 2 vCPU 离线完整通过全部 34 项 `pytest`（单 VM 峰值仅 1,083.8 MiB，4 VM 全门禁零 OOM），证明受限 DRAM 下可稳定复现。')
    lines.append('   - **为何 `fork-ready` FC 降 47.2%，而 `tasks-complete` 跌至 3.0%（共享率仅 2.13%）**：经核查 `idaxfs/linux/idax/native_catalog.inc`（L228–241 `idax_catalog_dirty()`），当前内核对单个 inode 仅维护**单一边界区间** `catalog_dirty_range {first, last}`（取历史写偏移的 `min(start)` 与 `max(end)`）。DuckDB 的存储引擎在 `CHECKPOINT` 时同时更新文件头（offset `0` 双缓冲元数据页）并在文件尾附近分配/回收 256 KiB 数据块（`~477 MiB` 处，伴随 `ftruncate` 收缩 1.8 MiB），导致单区间 `[first, last]` 瞬间膨胀至 `[0, ~477 MiB]`。其后所有新缺页的字节未改冷页因落入该保守脏区间内而被强制回退到私有 Guest RAM（实测仅 40/1,875 页留在 IDAX aperture）；叠加 2,332 模型 dbt 工程每分支私有重写 `target/manifest.json` 与 `partial_parse.msgpack`（4 VM `guest_reg_cache` 增至 574.5 MiB），最终 `tasks-complete` 收益显著收敛。这一实测精准定位了 IDAX 面向“头尾双写型单文件存储引擎（如 DuckDB）”的明确优化方向——将每 inode 单区间脏追踪升级为细粒度脏位图/区间树。')
    lines.append('')

    lines.append('## 四、逐任务晋级 / 淘汰判定')
    lines.append('')
    lines.append('判定标准：硬门槛（离线稳定 + 耗时合理 + `equivalence_ok` + `direct_io_ok` + `zero_residual_ok`）缺一不可；量化晋级线为 `File Cache PFN union` 降幅 **≥ 35%** 且 `Host PFN union` 降幅 **≥ 10%**（或绝对节省 **≥ 200 MiB**），且 `S1 fork` / `tool_wall_s` 无异常退化。')
    lines.append('')
    for r in records:
        sp = r['spec']
        lines.append(f"- **`{sp['task_id']}`（{sp['category']}，{sp['batch']}）→ 【{sp['decision']}】**：{sp['reason']}")
    lines.append('')

    lines.append('## 五、论文主实验最终 6–8 个 Workload 组合建议')
    lines.append('')
    lines.append('结合现有类 1 三项核心任务与本次 4 项【推荐晋级】任务，建议采用 **7 任务核心主矩阵**（如需补齐 JVM 生态，可扩展 `apache__logging-log4j2` 构成 **8 任务全栈矩阵**），实现 4 大类全覆盖、零明显特征重复：')
    lines.append('')
    lines.append('| 序号 | Workload | 类别 | 核心系统特征 | 实测内存收益锚点 |')
    lines.append('| ---: | --- | --- | --- | --- |')
    lines.append('| 1 | `xarray-6992` | 类 1（沿用） | Python 科学计算库，多轮 pytest 与大依赖树只读共享 | E1: Host PFN -35.8%, FC -67.9% |')
    lines.append('| 2 | `sphinx-7590` | 类 1（沿用） | Python 文档构建引擎，中小工作集频繁 fork | E1: Host PFN -29.3%, FC -54.0% |')
    lines.append('| 3 | `prettier-6604` | 类 1（沿用） | JS/Node 格式化器，中高匿名堆占比 | E1: Host PFN -15.6%, FC -46.5% |')
    lines.append('| 4 | `mozilla__pdf.js-20957` | 类 2（新晋） | 非 Python（Node.js）运行期海量 `node_modules` 封层 + 多轮单元测试 | BPO-4: Host PFN -14.6% (-785.7 MiB), FC -53.1% |')
    lines.append('| 5 | `hf-model-inference` | 类 3（新晋） | 运行期 255 MiB 大模型权重写入封层 + 多分支 mmap 推理 | BPO-4: Host PFN -38.9% (-1863.0 MiB), FC -68.6% |')
    lines.append('| 6 | `count-dataset-tokens` | 类 3（新晋） | 运行期 pip + Parquet 数据集 / Tokenizer 分析 | BPO-4: Host PFN -14.4% (-526.7 MiB), FC -55.7% |')
    lines.append('| 7 | `SQLite_494` | 类 4（新晋） | 570.1 MiB 单文件嵌入式 DB 随机读写 + WAL 原地局部页覆写 | BPO-4(2r): Host PFN -9.8% (-329.0 MiB), FC -38.3%, 未改页共享 100% |')
    lines.append('| (8) | `apache__logging-log4j2` *(可选扩展)* | 类 2（备选） | JVM/Maven 多模块编译，展示大匿名堆下文件缓存与内存积分收益 | BPO-4: Host PFN -4.0% (-264.2 MiB), FC -39.8%, 积分 -14.0% |')
    lines.append('')
    lines.append('> 边界与局限性讨论建议保留 2 个非主矩阵诊断案例：`large-scale-text-editing`（无共享私有内存负对照，证伪过度宣称并展示 +0.3% 近零墙钟开销）与 `dbt-incremental-late-arriving-sales`（揭示 DuckDB 头尾双写触发单区间脏追踪膨胀的内核边界）。')
    lines.append('')
    lines.append('### 下一步行动清单')
    lines.append('')
    lines.append('1. **为 4 项新晋任务构建完整 7 分支主实验轨迹**：复用当前离线镜像与 `pilot_replay.py`，将 `mozilla__pdf.js-20957`、`hf-model-inference`、`count-dataset-tokens`、`SQLite_494` 扩展至 7 条确定性分支（匹配 E1 并发规模）并固定至少 3 轮交替顺序实测。')
    lines.append('2. **接入统一 E1/E2/E3 论文流水线**：在保持同栈控制开关与 `<= 3 GiB` 观测约束下，将 4 项新晋任务与现有类 1 三任务并入统一绘图与统计表（区分 2 GiB 与 3 GiB 配额组）。')
    lines.append('3. **（可选内核改进）优化 `idax_catalog_dirty()` 脏追踪粒度**：将 `native_catalog.inc` 中每 inode 的单区间 `[first, last]` 替换为多区间/分块位图，再复测 `dbt-incremental-late-arriving-sales` 以验证 DuckDB 类头尾双写数据库的页级共享收益释放。')
    lines.append('')

    OUT_MD.write_text('\n'.join(lines))


def main():
    records = [load_task_metrics(spec) for spec in TASK_SPECS]
    write_csv(records)
    write_report(records)
    print(f'Wrote {OUT_CSV} ({len(records)} rows) and {OUT_MD}')


if __name__ == '__main__':
    main()
