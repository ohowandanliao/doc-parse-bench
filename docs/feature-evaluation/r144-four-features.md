# r144 上线汇报：四专项回归集

2026-12-12 上线汇报的四专项计分范围为 **60 篇 PDF、167 个用例**：附录 74、页眉页脚 29、图片与印章 38、图表 26。历史对比和统一新标准都用这 167 个用例；比较模型时，应使用同一评分标准。这不是 36 篇、47 个问题的 Badcase 闭环统计，也不是 SangforBench 的 282 篇主线评测。

## 冻结 GT

- [四专项全量合并 GT](../../data/four_features_gt/四专项全量合并GT.json) 包含 **64 篇、177 个用例**。其中 10 个标为 `diagnostic_only: true`，不参与采集计划或评分；其余 167 个用例按 `document_id` 去重覆盖 60 篇。4 篇文档只有诊断项。
- 合并 GT 的 SHA-256 为 `43e19147e4a0584d96ec8124e1d782cfc5b67939f2bbbe5d949deda5449a3bd8`。仓库原有的 [44 篇回归 GT](../../data/four_features_gt/四专项回归集.json) 独立保留，不能用它复现 167 个用例的口径。

## 原始资料

原 PDF 与源标注不进 Git。独立包 `Full282-四专项合并GT源资料-20261204.tar.gz` 包含 64 份 PDF（`sources/`）、对应的结构化源标注（`gt_ir/documents/`）、`source-index.json`、冻结 GT 和 `SHA256SUMS`。解包后在包根目录运行 `sha256sum -c SHA256SUMS`。重新推理时，只采集正式用例引用的 60 篇 PDF；来源按 `document_id` 和 `pdf_sha256` 核对。用例标签只供评分，不作为推理输入。

## 评测

已有成品时，直接使用冻结 GT 与同批成品 ZIP，不需要原 PDF。成品分组和命令参数见[四专项成品评测](delivery.md)。

```sh
docbench evaluate-feature-delivery \
  --gt data/four_features_gt/四专项全量合并GT.json \
  --zip /path/to/p2t-finals.zip \
  --model round144 \
  --output /path/to/new-results
```

核对 `metrics.json` 的 `gt_sha256` 和 `cases.json` 中的用例 ID。GT 固定的是样本和计分范围；复现历史分数还需要对应策略的成品 ZIP 和当时的评分标准。
