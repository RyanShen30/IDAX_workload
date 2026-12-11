# IDAX_workload — IncrementalDAX 候选 Workload 初筛试跑仓库

本仓库保存 IncrementalDAX（IDAX）9 个候选 Workload（覆盖类 2 构建演化、类 3 大文件/模型/数据处理与负对照、类 4 单文件嵌入式数据库）的**极简 BPO-4 初筛对照评测框架、离线镜像构建配方、标准化任务包与全量实测数据**（OverlayBD vs IDAX）。

- 完整初筛总报告：[results/PILOT_REPORT.md](results/PILOT_REPORT.md)
- 全量 9 任务汇总表：[results/pilot_summary.csv](results/pilot_summary.csv)

---

## 1. 实测结果速览

> 物理机直跑 Firecracker（宿主内核 `6.19.9-idax-asb-host`，Socket 0 16 核锁频 2.0 GHz，KSM=0），4 路并发（1 父 `prefix` → S1 Fork 3 子 → 4 并发 `suffix`）。全部 9 项均通过 `O_DIRECT`、4 分支退出码与 `verify.json` 等价性、零残留核验（`SQLite_494` 为 2 轮交替均值，其余 1 轮；变化量均为 IDAX 相对 OverlayBD，负值表示更省/更快）。

| 大类 | 任务 ID | 单 VM 配额 | 总物理内存变化 (ΔMiB) | 结束时文件缓存变化 | 容器峰值内存变化 | 全程内存×时长积分变化 | 结论 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 类 2 | `mozilla__pdf.js-20957` | 2048 MiB | **-14.6%** (-785.7) | **-53.1%** | -14.7% | -13.2% | **适合**（Node 海量依赖共享） |
| 类 2 | `apache__logging-log4j2` | 3072 MiB | -4.0% (-264.2) | -39.8% | -6.4% | -14.0% | **可选**（JVM 堆占比大，可补生态） |
| 类 2 | `build-cython-ext` | 2048 MiB | -5.2% (-154.8) | -58.8% | -0.5% | -1.4% | 不适合（收益偏小且与类 1 Python 重叠） |
| 类 3 | `hf-model-inference` | 3072 MiB | **-38.9%** (-1863.0) | **-68.6%** | -35.4% | -40.0% | **适合**（AI 大权重推理，收益第一） |
| 类 3 | `count-dataset-tokens` | 2048 MiB | **-14.4%** (-526.7) | **-55.7%** | -13.8% | -9.2% | **适合**（数据处理与分词，零速度损耗） |
| 类 3 | `reshard-c4-data` | 3072 MiB | -17.6% (-1993.7) | -3.0% | +13.5% | +5.8% | 不太适合（4 路重度写导致峰值涨、变慢） |
| 类 3 | `large-scale-text-editing` | 2048 MiB | +0.2% (+9.6) | -0.5% | +7.9% | +3.8% | 不适合（无共享反面例子，墙钟 +0.3%） |
| 类 4 | `SQLite_494` *(2 轮)* | 2048 MiB | **-9.8%** (-329.0) | **-38.3%** | -10.0% | -17.9% | **适合**（单库局部改写，未改页 100% 共享） |
| 类 4 | `dbt-incremental-late-arriving-sales` | 3072 MiB | -2.4% (-92.5) | -3.0% | -4.8% | -6.0% | 不适合（DuckDB 头尾双写/truncate 触发整段判脏，共享率 2.1%） |

配合原有 3 个类 1 任务（`xarray-6992`、`sphinx-7590`、`prettier-6604`），上述 **4 项适合任务**（`hf-model-inference`、`mozilla__pdf.js-20957`、`count-dataset-tokens`、`SQLite_494`，加可选 `apache__logging-log4j2`）可组成 **7–8 个特征丰富、无重复的主实验 Workload 集合**。

---

## 2. 仓库目录结构

- `launcher/`：薄封装评测框架
  - `pilot_env.py`：路径、本地 registry、环境隔离与配置加载
  - `pilot_replay.py`：非 SWE 通用 Guest 命令回放器（保留 `IDAX_REPLAY_DRAIN_HEAD=1` 与 `pipefail`）
  - `pilot_eval.py`：BPO-4 评测主控（频控/KSM 管控、cgroup 积分、PFN 采样、等价性与零残留校验、单文件页级 CoW 探针）
  - `prepare_task.py`：全部 9 项任务标准化包生成脚本
  - `summarize_pilot.py` / `summarize_batch1.py`：原始 JSON 聚合与 CSV/Markdown 报告生成脚本
- `images/`：7 项离线化/自建镜像的 `Dockerfile`（`hf_model_inference`、`count_dataset_tokens`、`build_cython_ext`、`pdfjs_20957`、`log4j2`、`sqlite_494`、`dbt_retail`）
- `tasks/<task_id>/`：9 项任务的标准化定义（`task.json`、`segments/{prefix,suffix_0..3}/actions.tsv`、`verify.sh`）
- `results/`：
  - `PILOT_REPORT.md`：完整 5 章节初筛总报告
  - `pilot_summary.csv` / `batch1_summary.csv`：结构化汇总数据
  - `runs/<task_id>-<utc>/`：各任务完整实测证据（`result.json`、`benchmark-host.json`、三阶段 `*-memory.json`、`memory-current.csv`、`fork-timeline.jsonl`、`cow-probe.json`、`branch_*/verify.json`）

---

## 3. 复现说明

评测依赖宿主机原生支持 `KVM_IDAX_SOURCE` 的内核（`6.19.9-idax-asb-host`）、本地 `IncrementalDAX/IDAX_sandbox` 已构建二进制与本地 OCI registry（`localhost:15000`）：

```bash
# 1. 生成任务包
python3 launcher/prepare_task.py --task SQLite_494

# 2. 运行单任务极简 BPO-4 对比（需 root 权限控制 cgroup/cpufreq/KSM/pagemap）
sudo python3 launcher/pilot_eval.py --task SQLite_494 --rounds 2

# 3. 汇总生成 CSV 与总报告
python3 launcher/summarize_pilot.py
```
