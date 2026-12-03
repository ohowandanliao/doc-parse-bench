# 四功能评测运行指南

## 1. 评测输入

运行评测需要仓库中的 `data/four_features_gt/四专项回归集.json` 和待评分的成品 ZIP。ZIP 的目录结构见[四专项成品评测](delivery.md)。

原 PDF 用于人工复核、补标和重新采集成品，从本地数据包取用。原图可从 `four_features_resources.tar.gz` 内的 `data/four_features_gt/sources/` 提取。

## 2. 评测运行命令

在仓库根目录执行：

```sh
.venv/bin/docbench evaluate-feature-delivery \
  --gt "data/four_features_gt/四专项回归集.json" \
  --zip "/path/to/retained-products.zip" \
  --model origin \
  --output "artifacts/reports/four-features-20261203"
```

## 3. 评测逻辑改造说明
- **Best-effort Attribution**: 逻辑改动于 `delivery.py`，通过 IoU 和文本相似度加权取代硬性拒绝，解决了微小对齐误差导致的无效扣分。
- **符号标准化**: 增强了页脚匹配对 Unicode 破折号的鲁棒性。
