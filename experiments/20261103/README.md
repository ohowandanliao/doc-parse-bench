# 2026-11-03 历史批次

这里保存固定结果包、旧 GT 和模型组合的实验编排代码。四个脚本原位于 `scripts/`，2026-11-16 整理到本目录；项目根路径与脚本间引用已同步修正。

新评测从 `docbench run`／`evaluate`／`collect` 进入，标题指标从 `docbench rescore-agentbuilder` 进入。本目录脚本固定了 81／129 份数据、66 份报告及模型标签，不适合直接替换成新数据运行。

| 脚本 | 保留用途 | 批次依赖 |
| --- | --- | --- |
| `evaluate_result_bundle.py` | 导入当时的 JSONL 包、运行双前处理对照、汇总 | 冻结的 81／129 文档、旧 `standard/prepared` GT |
| `compose_mineru_benchmark.py` | 三款 MinerU 的规则／VLM 后处理实验 | `results-only-20261103`、外部 `mineru-vlm-compose` 与推理配置 |
| `complete_official_scores.py` | 复用旧匹配对补评公式和 Overall | 30 份固定报告、本机 TeX 环境 |
| `summarize_results.py` | 核对 66 份来源并生成历史汇总 | `combined/sources.json`、报告哈希与旧总账 |

这些脚本依赖的历史产物仍在 `artifacts/runs/`，未移动。代码中固定的日期和数量是复现条件；更改它们不能自动得到适用于任意数据的入口。活动 `annotated-20261111` GT 的路径见 `data/active_gt.json`，历史分数不能直接复用到这个版本。

在项目根目录查看已保存来源是否仍一致，不重跑推理或评分：

```bash
.venv/bin/python experiments/20261103/summarize_results.py
```

该命令会重写 `artifacts/results/` 的历史汇总和 `docs/评测结果汇总.md`。另三个脚本支持 `--help`；实际运行评测、CDM 或 VLM 需具备对应历史输入、依赖与服务。这里只迁移和检查代码，不重新调用模型。
