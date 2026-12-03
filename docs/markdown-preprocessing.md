# Markdown 前处理与历史兼容

日常不要求每个模型运行 legacy 两组。图片替换是独立格式工具；原 details 清洗组合保留给历史复现，不是模型 chart_analysis 或独立图表专项开关。最终数据与任务边界见 [评测方案](dataset-evaluation-design.md)。

## 独立使用

```bash
# 仅替换 base64，保留 details；适合生成 review 副本
docbench prepare-markdown /path/to/raw_md /path/to/review_md --replace-images

# 仅应用旧 details 规则，不做 base64→占位符替换
docbench prepare-markdown /path/to/raw_md /path/to/details_md --expand-details
```

源文件保留，输出目录需为空；manifest 记录开关、变化文档数与来源哈希。`prepare-markdown` 两项默认都关闭；`prepare-legacy` 默认两项开启，也允许 `--no-replace-images`／`--no-expand-details` 独立关闭。

这些工具可准备任意后端的 Markdown 输入，但能运行不代表适合无条件使用。只为查看时操作 review 副本；计分时需记录输入策略。现有 `run` 也允许单独覆盖 `--replace-images`、`--expand-details`，不绑定数据集或评分器。

## 两项操作的真实作用

| 操作 | 行为与限制 |
| --- | --- |
| base64 替换 | 内嵌 Markdown／部分 HTML 图片整段换成固定占位符；原 alt／属性会丢失，不识别图表、不恢复 bbox，不替换普通图片路径 |
| details 清洗 | 匹配图片＋details；命中关键词或 Markdown 表格规则时用内部内容替掉整对，否则保留图片、删除 details；孤立 details 也会删除 |

因此“只处理 details”也可能删除图片，这是该旧规则本身的行为。占位符无法提供 MP FigureF1 所需坐标；Omni 还可能从图片 alt 提取公式候选，不能保证替换前后分数相同。

当前 standard 关闭两项清洗仍可能保留 visual_details。完整基础／图表内容分流和独立专项 scorer 尚待实现，不能靠本工具的开关宣称已实现。

## 原包依据与兼容

直接核查 [129 原评测代码包](../archives/129篇_原评测代码与Markdown标注.tar.gz) 内部源码：

| 原包内部位置 | 作用 |
| --- | --- |
| `scripts/replace_base64_images.py:22` | MD／部分 HTML base64→固定占位符 |
| `scripts/postprocess.py:17`、`:38`、`:45` | details 两类处理后，再替换残留 MD base64；原函数将它们绑在一起 |
| `pipeline.py:218`、`:240–244` | 预测评测前依次运行上述两步 |
| `docs/EVAL_GUIDE.md:20`、`:28` | 要求 MinerU 服务事先开启 chart_analysis；清洗函数不会开启它 |

原版 GT 路径不完全一致：CLI 主要清洗预测；`server.py:95–109` 的上传保存函数也用于 GT，上传 GT 会清洗；已有目录复用只复制。复现时需固定具体入口与输入，不能假定两边始终对称。

当前 [cleaning.py](../src/doc_parse_bench/compatibility/cleaning.py) 的 `replace_base64_images` 与 `process_chart_details` 可独立调用；`process_content` 保留原组合行为，`normalize_markdown` 按开关编排。对 1,677 份历史 Markdown 的函数对照验证，默认输出与原包逐字符串一致；这不等于重新评分。
