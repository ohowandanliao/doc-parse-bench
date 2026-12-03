# 验证结论与证据

本页保留 2026-11 月初旧 GT 实验的验证结论、证据位置和解释边界，不作为逐次运行日志。
当时完整测试 **54 项通过**；2026-11-16 代码整理后为 **79 项通过**，详见 [项目代码整理](code-organization.md)，未重新推理或评分。
文档中的数据覆盖与数值对账不等于对所有预测做过人工正确性验真。

## 数据与适配

- 当时 GT 为 81 篇／597 页、8355 个终态块；551 页来自完整人工快照，46 页使用链路 revision，保留来源审计。活动 GT 已于 2026-11-11 切换，见 [GT 切换记录](GT切换与跨页转换_20261111.md)。
- 已导出页面与文档两套原生输入，跨页关系含 147 条有效去重链接；预测不继承 GT 的连接。
- Unlimited OCR 2 的原生解析曾与官方转换器对账 9961 块，类别、正文、层级、页码一致，并保留空页。
- Unlimited OCR 2 只有 540/597 页，两份截断导致缺 57 页，按空预测／残缺全文计分，未补造内容。
- 新 MinerU 3.1 有 83 个空表正文块，部分表格已提前跨页合并；缺少的逐页结构不可恢复。
- 旧 MinerU／NaviDC 缺标题层级，部分模型有重复输出，Logics 缺图像坐标；限制与证据见 [模型适配](model-adapters.md)。

## 原生评分与性能适配

OmniDocBench、MPDocBench 均使用真实样本与全量预测运行过；保留配置、逐样本分数、日志及输入哈希。
原生匹配与指标定义未被历史实现覆盖。FormulaCDM 未计算时保留空值，不用公式编辑距离或历史 Excel 分数补官方 Overall。
精确 TEDS 加速与上游共用解析、树结构和代价定义；1590 项真实表格与 160 项随机对照一致，容差为 `1e-10`。
该验证覆盖合并单元格、空单元格及嵌套文本，不使用近似距离或超时零分替代精确结果。
公式转换缓存只复用相同输入与超时配置的成功结果，失败／超时继续执行原处理；真实样本的匹配元素、分项和汇总分数对照一致。

| 证据 | 位置 |
| --- | --- |
| TEDS 精确求解器对账 | `artifacts/quality/teds_solver_validation.json` |
| 公式成功缓存等价验证 | `artifacts/smoke/latex-success-cache/verification.json` |
| 新结果包输入、配置和来源核对 | `artifacts/runs/results-only-20261103/execution-verification.json` |
| 新结果包完成状态与同输入分数一致性 | `artifacts/runs/results-only-20261103/verification.json` |

## 三个独立榜

AgentBuilder 只使用 OmniDocBench 页面分项与页面 title，权重和既有 title 算法保持不变。
OmniDocBench 与 MPDocBench 各自展示原生指标；旧 MPDocBench／历史 JSON 的同名加权分不进入 AgentBuilder 榜。
汇总入口为各目录的 `summary.md`，三个榜在 `leaderboards/<榜名>/summary.{md,csv,json}`。
129 篇 `legacy_compat` 的历史分项和加权分另列，不进入三个正式榜。
榜单来源与旧分隔离的核对见 `artifacts/runs/results-only-20261103/combined/three-leaderboards-verification.json`。

已完成结果另用 `experiments/20261103/summarize_results.py` 核对并整理到 [统一入口](../artifacts/results/README.md)：66 份来源的分数／provenance 哈希与既有清单一致，同数据同后端的 GT 一致，规范化分数与原总账逐项一致。主榜采用 30 份报告：9 个原始配置＋6 个 MinerU 派生配置，各运行两个原生评测器，统一关闭 legacy；三个榜均展示这 15 个配置，并注明处理方案。余下 36 份作历史／清洗对照。20 个旧汇总 Markdown 已删除，原文与哈希归入 `artifacts/results/history/retired-summaries.json`；原始报告未移动。整理过程未推理或重新评分，核对记录在 `artifacts/results/verification.json`。

## 129 篇历史复现

历史第 13 行 `p2t1.5.0_mineru3.1.14_fix`、第 14 行 B9 标题规则版均完整复跑 129 篇，八项非 CDM 指标与参考对账一致。
既有 title 实现曾对 1677 份可对齐历史 Markdown 逐份比较，保持原算法结果。
第 1 行开源 MinerU 的 raw／fix 结果仍有多项差异，原因未完全定位；不能只归因于清洗，也不能宣称整张历史表已复现。
旧总体分在加入 title 前聚合、逐文档分包含 title 的差别单独保留，不把两者混成一个指标。
历史集把部分统计图写成数据表，且缺少与新集同等级别的页／关系标注，不能与新集直接排名。

| 证据 | 位置 |
| --- | --- |
| 第 13、14 行逐列对账 | `artifacts/runs/legacy/comparison/P2T-1.5/`、`P2T-1.5-TitleRules/` |
| 第 1 行未完全复现记录 | `artifacts/validation/legacy-opensource/` |
| 历史参考与公式证据 | `data/legacy/results/`、`data/legacy/formula_cdm/` |

## 前处理与组合处理

历史两步清洗已与原函数对照 1677 份历史 Markdown，默认输出逐字符串一致；两个开关可独立使用，源文件保留。
这证明历史兼容，不证明清洗适用于新 native 任务；日常不要求 standard／legacy 双跑，旧对照在 `artifacts/reports/standard-vs-legacy/` 留存。
MinerU 结构组合已完成 243 份来源审计和 24 份新增原生评分报告：238 次成功图文请求，5 份无候选保留规则结果。
规则／VLM 的来源片段、阅读顺序、图表 details 和图注保留已独立核对；语义误合并仍可能发生，部分原生续接也未沿用。
组合证据在 `artifacts/runs/compose-20261103/final-verification.json` 与 `audit-subagent/`，不把来源守恒当作分数提升证明。

## 尚未完成的专项

当前 native GT 区分 table／chart，但没有完整的人工审核图表数据表；各模型保存的图表内容与坐标也不齐全。
JSON 图表内容仍可能经 `visual_details` 进入 standard 输出，严格附加内容隔离尚未实现、也未验证。
完整图表专项需同时满足 GT 与预测支持范围，未来只作为三个榜的附加项，不改基础分。
上述 54 项测试、来源审计与评分对账均不能替代这项尚未完成的工作。
