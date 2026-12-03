# 架构

本工程负责标注与预测适配、评测输入导出、隔离运行两个原生评测器，以及生成三个独立榜。
日常评测使用固定数据版本和 standard 配置；不默认再跑一套 legacy 对照。
legacy CLI 与独立清洗开关仍保留，主要用于复现旧结果；数据集和评测器始终显式选择。
前处理的具体行为见 [Markdown 前处理](markdown-preprocessing.md)，评分定义见 [评测口径](evaluation.md)。

## 数据与评分流

```mermaid
flowchart LR
    A[标注快照] --> B[统一 GT Document]
    C[已有模型输出] --> D[统一预测 Document]
    D --> E[页面 Markdown]
    D --> F[预测自己的原生关系或显式后处理]
    F --> G[文档 Markdown]
    B --> H[OmniDocBench 页面 GT]
    B --> I[MPDocBench 文档与关系 GT]
    E --> J[OmniDocBench 子进程]
    H --> J
    G --> K[MPDocBench 子进程]
    I --> K
    J --> L[OmniDocBench 原生榜]
    J --> M[页面分项与自定义 title → AgentBuilder 榜]
    K --> N[MPDocBench 原生榜]
    O[显式历史 Markdown 配置] --> P[legacy_compat 历史区]

Q[MinerU /file_parse raw middle_json] --> R[PDF2Text mineru_filters 离线回放]
R --> S[四功能 IR 与清除率矩阵]
```

AgentBuilder 固定使用 OmniDocBench 页面分项与页面 title；MPDocBench 和历史兼容分数不进入该榜。
每个汇总目录的 `summary.md` 是三个榜的入口，产物在 `leaderboards/<榜名>/summary.{md,csv,json}`。
129 篇历史兼容结果放在独立历史区，不作为第四个正式榜。

## 源码职责

| 模块 | 职责 |
| --- | --- |
| `schema.py` | Document、Page、Block 的契约、读写与基础校验 |
| `annotations.py` | 标注快照叠加、坐标与页面关系转换、GT 审计 |
| `predictions.py`、`mineru_native.py` | 模型输出适配、原生类型／层级／关系保留 |
| `unlimited_ocr2_parser.py` | 原生 PAGE／BLOCK／LEVEL／跨页 token 解析 |
| `markdown.py`、`exporters.py` | Markdown 渲染、两种 GT 与预测输入导出 |
| `context.py` | 预测原生关系及显式启用的保守合并；不读取 GT 链接 |
| `compose_bridge.py` | 外部文档组合 IR 的来源页投影与整篇导出 |
| `charts.py` | 已审核 sidecar／显式 provider 接口；不代表完整图表专项已实现 |
| `metrics.py`、`leaderboards.py` | 指标提取、既有 title 算法、三个榜及历史分隔离 |
| `heading.py`、`agentbuilder_v2.py` | 文档标题树、TitleTree-v2 和冻结输入下的新旧指标复测 |
| `feature_evaluation/`、`mineru_middle.py` | PDF2Text 四功能正式计分、结构化回放和批次证据，及共用的 MinerU IR 转换 |
| `backends/runner.py`、`backends/worker.py` | 覆盖率、配置、原生评测子进程、日志与来源记录 |
| `backends/exact_teds.py` | 复用上游树结构与代价的精确距离加速 |
| `backends/latex_cache.py` | 可选缓存成功的相同公式转换；不缓存失败回退 |
| `compatibility/` | 历史 Markdown 匹配与清洗兼容逻辑 |
| `profiles.py`、`pipeline.py`、`cli.py` | 配置、前处理选项与运行编排 |
| `benchmark.py` | 批量状态、已完成结果收集与汇总入口 |
| `quality.py`、`repetition.py`、`history.py` | 数据质量、重复输出证据与历史逐列核对 |

通用入口由 `src/doc_parse_bench/` 和 `tests/` 维护；固定 2026-11-03 批次的四个脚本放在 `experiments/20261103/`，不作为新数据集的入口。历史页面 AgentBuilder 仍由 `run` 生成，文档标题树版本通过独立的 `rescore-agentbuilder` 计算。整理依据及保留边界见 [项目代码整理](code-organization.md)。

## 运行与扩展边界

两个评测器含同名模块，必须在独立子进程中导入；各任务保留自己的 `runtime/result/`、日志和 provenance。
关闭 CDM 只屏蔽未启用的可选渲染模块，不改变其他指标。缓存与精确加速的验证见 [验收记录](validation.md)。
新适配器只把已有预测映射为 Document，不从 GT 补正文、坐标、标题或续接关系。
后处理输出使用独立实验标签和目录，保留原始输入与结构决策；来源审计不替代语义正确性评测。

## 当前图表边界

GT 的 native 任务区分 table 与 chart，但预测侧尚未实现严格的图表附加内容隔离。
新版 MinerU JSON 的 `chart.content`／图像识别内容会被包装为 `metadata.visual_details`，渲染时附在图片标记之后。
standard 不执行历史 details 清洗，但仍保留这些内容；不能把它解释为已经屏蔽图表转录表或视觉描述。
完整图表专项还需同时核对 GT 与模型输出的支持范围；未来应作为三个榜的附加分项，保持基础分定义不变。
