# OmniDocBench vendor 版本说明（2026-12-22 17:00 更正版）

## 结论

`doc-parse-bench` 同时保留两版 OmniDocBench 评测器，**默认仍走官方 main（f133a71）**：

| 版本 | 目录 | 选择方式 | 说明 |
|---|---|---|---|
| **f133a71**（2026-09-11，opendatalab 官方 main）| `vendor/OmniDocBench-f133a71` | **默认**（`omni_vendor=None`） | `rescore-agentbuilder`、pipeline profile 等不传参的调用都走它 |
| **0f468af**（2026-11-23，dt-yy fork “Accelerated TEDS”，合并 `aea6796`）| `vendor/OmniDocBench` | `--omni-vendor 0f468af` / `evaluate(..., omni_vendor="0f468af")` | 对外报 1123 版数字时显式选它 |

- 两个 vendor 各自带同一处 3 行本机补丁：`src/metrics/cdm/modules/latex2bbox_color.py` 把 `\mathcolor` 替换为 `\color`（本机 TeX Live 2022 的 xcolor 没有 `\mathcolor`；不补丁 `formula_cdm` 直接变 0）。
- provenance 记 `omni_vendor`（vendor 目录名）与 `commit`（各 vendor `git rev-parse HEAD`：`0f468af…` / `f133a71…`）。

## 0f468af 相对 f133a71 改了什么

- 新增 `src/metrics/_fast_teds.py`、`_teds_kernel.pyx`、`_teds_strategy.py`、`_teds_strategy_kernel.pyx`、`TEDS_LICENSE`、`setup.py`（有编译内核才用，否则 fallback 纯 Python APTED）
- `table_metric.py`：`try: from ._fast_teds import compute_distance except ModuleNotFoundError`
- `core/metrics.py` / `cal_metric.py` / `eval_report.py`：**不再算 `TEDS_structure_only`**，TEDS payload 兼容 `(score, structure)` 元组
- `configs/end2end.yaml`、`dataset/*` 等其余文件完全相同

## 实测（同一份 r50s native 预测，1651 页）

| 量 | f133a71（91 跑） | 0f468af（luting 跑 / 91 跑） |
|---|---:|---:|
| text_block Edit_dist (page) | 0.0446908 | 0.0459360 |
| table TEDS sample `all` | 0.8974321 | 0.8974321 |
| table TEDS page `page.ALL` | 0.9335435 | 0.9335435 |
| display_formula CDM sample `all` | 0.9698053 | 0.9733435（luting）/ 0.9698053（91） |
| display_formula CDM page `page.ALL` | 0.9748573 | 0.9770614（luting）/ 0.9748573（91） |
| reading_order Edit_dist (page) | 0.1317665 | 0.1329875 |
| **官方 notebook overall（page-level）** | **95.4570** | **95.4890（luting）/ 95.4155（91）** |
| `omnidocbench_overall`（doc-parse-bench 旧口径：text page + TEDS/CDM sample） | 94.0849 | 94.1613 |

要点：

1. **两版 TEDS 逐位相同**（README 的 “Accelerated TEDS 数值不变” 成立）；新增的 `_fast_teds` 在本机没编编译内核，走的是原 APTED，结果也一致。
2. 以前文档里 “TEDS 0.8974 → 0.9336 = 评测器版本差” 是**口径弄错**：0.8974 是 sample-level `all`，0.9336 是 page-level `page.ALL`。两版各自的两级数值都一样。
3. 真·版本差只有 **+0.03**：text −0.0012、RO −0.0012（来自 2 页 `quick_match_truncated_timeout` 走 fallback：`docstructbench_enbook-zlib-o.O-17208435.pdf_105/57.jpg`）。
4. **官方 notebook 口径是 page-level**：`overall = (1 − text_edit + CDM_page + TEDS_page) / 3`（`eval_metric_result.json` 的 `page` 块；`eval_run_summary.json` 的 `notebook_metric_summary.overall_notebook` 也是它）。doc-parse-bench 旧的 `omnidocbench_overall` 用 sample-level 的 TEDS/CDM，比官方口径低 ~1.4 分 —— **这是历史口径，不是版本差异**。
   - 为兼容旧结果，旧字段不动；`summarize()` 新增 page-level 字段：`table_teds_page`、`formula_cdm_page`（f133a71 还有 `table_teds_s_page`），`normalize_report_metrics()` 派生 `omnidocbench_overall_page`。
5. **91 本地的 CDM 与 luting 差 0.0022（overall 0.07）**：91 是 TeX Live 2022（xcolor 无 `\mathcolor`，用 `\color` 字符串替换，上下标不被颜色覆盖）；luting 是 TL2023，xcolor 自动加载 `mathcolor.ltx`（会扫描并把 `^`/`_` 纳入颜色范围）→ 2352 个公式样本里 146 个 CDM 分数有差。试过把 TL2023 `mathcolor.ltx` 打补丁（适配 TL2022 的 `\current@color` 等内部名，装到 `~/texmf/tex/latex/mathcolor/mathcolor_tl2022.ltx`，模板 `\input` 它）→ 40 页子集 CDM 0.99635 → 0.99795（方向对），但未用全量复验，后来回退了，保持与已发布数字一致。
6. `exact_teds=True` 与 0f468af 兼容（`exact_teds.install` 打的还是 `TEDS.evaluate`；单测结果与不 patch 完全一致）。

## 用法

```bash
# 默认官方 f133a71
docbench evaluate --backend OmniDocBench --gt ... --pred ... --output ... --cdm --exact-teds
# 1123 版
docbench evaluate --backend OmniDocBench --gt ... --pred ... --output ... --cdm --exact-teds --omni-vendor 0f468af
```

环境变量 `DOC_PARSE_BENCH_MATCH_WORKERS`（默认 1）可提高 page match 并发；结果与并发无关。
