# 四功能评测运行指南

## 1. 数据存放位置 (已隔离)
- 清单: `data/four_features_gt/四专项回归集.json`
- 标注: `data/four_features_gt/annotations/`
- 资源: `data/four_features_gt/sources/`

## 2. 评测运行命令
# 在根目录执行：
.venv/bin/docbench evaluate-feature-delivery \
  --gt "data/four_features_gt/四专项回归集.json" \
  --zip "/path/to/retained-products.zip" \
  --model origin \
  --output "artifacts/reports/four-features-20261203"

## 3. 评测逻辑改造说明
- **Best-effort Attribution**: 逻辑改动于 `delivery.py`，通过 IoU 和文本相似度加权取代硬性拒绝，解决了微小对齐误差导致的无效扣分。
- **符号标准化**: 增强了页脚匹配对 Unicode 破折号的鲁棒性。
