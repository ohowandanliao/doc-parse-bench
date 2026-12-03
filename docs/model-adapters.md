# 模型适配与输入限制

适配器消费已有预测，不运行 OCR，也不借 GT 修复识别内容。
本机参考工程在 `Documents/OCR-Models/`，来源清单见 [OCR 官方代码来源](../../OCR-Models/OCR官方代码来源.md)。
当前汇总保留新 MinerU 3.1、4.x 标准／高级版及其他已评模型，排除最初的旧 MinerU 基线；旧适配器与产物仍保留作兼容。

## 输入契约

| 输出／适配器 | 输入 | 保留内容与转换 |
| --- | --- | --- |
| `MinerU-3.x` | 原生 content_list 数组 | `page_idx` 从 0 开始；正文、表格、代码、列表和嵌套注释 |
| `MinerU-4.x` | `pages[].blocks` | 页码从 1 开始；嵌套 captions／footnotes、层级、bbox、显式 `continues_prev` |
| 旧 `MinerU` | `pages[].blocks` | 原有类型、bbox、content、`merge_prev`；不冒充新版本结果 |
| NaviDC／TeleOCR | `pages[].blocks` | 结构化标题、文本、HTML 表格及预测自身关系 |
| OvisOCR2 | `pages[].md`，blocks 可为空 | Markdown 标题／表格／正文；从 `images/bbox_l_t_r_b.jpg` 解析视觉坐标 |
| Unlimited OCR 2 | 优先使用 `raw` token 字符串 | 重新解析 PAGE／BLOCK／LEVEL、跨页链、bbox；保留空页 |
| Logics／OXR 已交付结果 | 结果包中的明确 pages／blocks | 按已保存字段导入；模型标签不能证明原始推理参数 |
| Markdown | `.md`／`.txt` | 多页输入需明确 PAGE 或换页边界；纯全文不能恢复逐页块和坐标 |

所有模型共用同一导出与评分契约，准确版本和输入来源以各次 provenance 为准。
MinerU 格式依据本机 `render/_internal/content_list/v1.py`、`docs/next/middle-json/rendering.md`；
OvisOCR2 与 Unlimited OCR 2 的原生定义分别见 [模型页](https://huggingface.co/ATH-MaaS/OvisOCR2)、[官方转换器](https://github.com/baidu/Unlimited-OCR)。
预测目录优先读取顶层 JSON，否则读取 Markdown，再否则 txt，不递归混读多个输出版本。
复杂 middle JSON 必须先导出明确的 pages／blocks，程序不会猜测内部容器。

## 标题、表格与视觉内容

标题类型和层级来自预测；缺少 level 时记为一级，并标记 `level_source=default_missing_native_level`。
不能据此宣称恢复了原始标题树，也不通过对照 GT 调整层级。
空 list 容器不重复渲染，已有子块仍保留；表格转成 HTML 时保留 rowspan／colspan。
新版 MinerU 先展开嵌套图注、表注和脚注，保留 `code_body` 及原生列表内容。

JSON 中的 `chart.content` 和其他视觉识别内容会包装为 `visual_details`，再由 `render_block()` 附在图片标记后。
因此 **standard 仍保留附加内容**，不是已经实现了图表内容屏蔽；历史清洗也不等于严格的 native 图表隔离。
`chart_analysis` 是模型推理选项，评测不会自动补跑。完整图表专项尚未实现，需先确认 GT 与各模型实际输出是否足够支持。
未来图表专项应以附加项进入三个榜，不改现有基础分；当前状态见 [数据与评测设计](dataset-evaluation-design.md)。

## 已知输入限制

- MinerU 3.1 新包有 83 个表格块正文为空，涉及 16 篇；部分跨页表格已合并到前页，无法恢复原始分页表格。
  其按页表格分不能直接解释为与未合并输出完全相同的能力比较。另有三个未显式保存的空白尾页，按既有缺失策略处理。
- Unlimited OCR 2 的 `rd_545b7a21`、`rd_567fbc16` 达到 60,000 输出 token 上限，分别只返回 11/37、7/38 页，合计缺 57 页。
  文档文件齐全不代表内容完整；适配器不会补造缺页，重跑边界见 [推理说明](inference.md)。
- 原有 NaviDC 与旧 MinerU 结果缺原生标题层级，限制 title／HeadTEDS 的解释。
- OvisOCR2、Unlimited OCR 2 和 Logics 的已保存输出均有重复异常；保留原文计分，证据见 [输出质量](output-quality.md) 及对应运行目录。
  Logics 还缺 image 块、bbox 和显式跨页关系字段，块内部公式重复不能仅靠“重复块数”判断。
- 129 篇新 MinerU 包只有最终 Markdown，不能伪造逐页结构去运行图文组合，也不具备完整 MPDocBench 块／关系 GT。

## 原生关系与组合处理

直接导出保留预测自己的 `merge_prev`、`continues_prev` 或原生 token 链；GT 关系不转移给预测。
Unlimited OCR 2 的 cross／append／MERGE 标记恢复为预测关系，不强制多个顶层标题成为单根。
`--context conservative` 是单独的启发式后处理实验，会记录连接证据；原页码缺口会阻止跨缺口连接。

`mineru-vlm-compose` 组合处理只读取预测和源 PDF，保留纯规则与规则＋VLM 两份 IR，再交给评测器。
默认流程会重新组装结构、隐藏页眉页脚；原生 `continues_prev` 仅作候选提示，部分原生连接不会重现。
来源片段守恒不证明合并语义正确，不能把它称为完全保留原生结构后的纯增量。
OmniDocBench 使用来源页投影，跨页元素的原片段留在各自页面；MPDocBench 使用完整逻辑合并结果。
结构调用最多发送 12 张页预览；无候选和失败回退分别记录，degraded 结果不冒充 VLM 成功。

## 历史结果与批次专用入口

下表是 2026-11-03 批次的旧 GT 实验，四个专用脚本已集中到 `experiments/20261103/`。新数据集使用 `docbench run`／`evaluate`／`collect`；历史脚本的固定数量与路径不适用于活动 `annotated-20261111` GT。

| 路径／脚本 | 用途 |
| --- | --- |
| [统一结果入口](../artifacts/results/README.md) | 81 篇全部模型及处理方案的统一对比、历史对照 |
| `experiments/20261103/summarize_results.py` | 核对已有来源后更新入口；不推理或重算评分 |
| `artifacts/runs/results-only-20261103/` | 新结果包原始评分、输入限制与运行证据 |
| `artifacts/runs/compose-20261103/` | 原始／规则／VLM 对照、代码快照、结构决策和独立审计 |
| `experiments/20261103/evaluate_result_bundle.py` | 结果包导入、已完成评分收集与汇总 |
| `experiments/20261103/compose_mineru_benchmark.py` | 明确配置后的结构组合及评分；`--phase report` 只重建报告 |

日常使用 standard 与固定数据版本；legacy 清洗保留作历史复现，不再推荐逐次双跑。
榜单定义与产物入口统一见 [评测口径](evaluation.md)，不从 MPDocBench／历史兼容同名字段混入 AgentBuilder 榜。
