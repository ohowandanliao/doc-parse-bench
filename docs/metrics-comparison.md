# AgentBuilder、OmniDocBench、MPDocBench 评分细则对比

以下以本仓库当前启用的评分实现和报告口径为准，分数统一用 0–1。
正式结果分成 AgentBuilder、OmniDocBench、MPDocBench 三个独立榜。AgentBuilder 是固定使用 OmniDocBench 页面分项与自定义 title 的汇总层；OmniDocBench、MPDocBench 分别保留各自原生指标。
同一个模型只有这一套正式 AgentBuilder 定义。MPDocBench 文档分项或 `legacy_compat` 历史分项计算出的旧同名加权分不得混入该榜。

## 指标覆盖与计分

↑ 越高越好，↓ 越低越好。“仅展示”表示会出现在 AgentBuilder 细则表，但不进入其加权总分。

| 评分细则 | AgentBuilder | OmniDocBench 原生指标 | MPDocBench 原生指标 | 检查内容 |
| --- | --- | --- | --- | --- |
| 文本识别 | OmniDocBench `text_accuracy` ↑，权重 30% | `text_edit` ↓ | `text_edit` ↓ | 归一化文本编辑距离；准确率为 1−编辑距离 |
| 表格编辑距离／准确率 | OmniDocBench `table_accuracy` ↑，仅展示 | `table_edit` ↓ | `table_edit` ↓ | 表格归一化字符串的编辑差异；准确率为 1−距离，不等于 TEDS |
| 表格 TEDS | OmniDocBench `table_teds` ↑，权重 30% | TEDS ↑ | TEDS ↑ | 表格树结构、单元格内容及合并关系的相似度 |
| 表格 TEDS-S | `table_teds_s` ↑，仅展示 | TEDS-S ↑ | TEDS-S ↑ | 只比较表格结构，不比较单元格文字 |
| 公式编辑距离／准确率 | `formula_edit` ↓、`formula_accuracy` ↑，仅展示 | `formula_edit` ↓ | `formula_edit` ↓ | 归一化公式字符串的编辑差异；准确率为 1−距离 |
| FormulaCDM | `formula_cdm` ↑，不计总分 | CDM ↑，进入官方 Overall | CDM ↑，进入官方 Overall | 公式渲染后的字符检测匹配；81 篇主榜另行补评，历史清洗对照保持原结果 |
| 阅读顺序 | OmniDocBench `reading_order_accuracy` ↑，权重 30% | `reading_order_edit` ↓ | `reading_order_edit` ↓ | 匹配后的元素阅读顺序；准确率为 1−距离 |
| 自定义标题 title | 同批页面的 `title` ↑，权重 10% | 非原生；用于独立 AgentBuilder 榜 | 非原生；不能用文档 title 替代页面 title | 标题内容 70%＋层级一致性 30% |
| 全文标题树 HeadTEDS | 不计入总分；MPDocBench 原生表单列 | 本配置无此项 | `head_teds` ↑ | 全文标题文字、顺序和父子树结构 |
| 续接文本内容 | 不计入总分；MPDocBench 原生表单列 | 本配置无此项 | `merged_text_edit` ↓ | 对 GT 标记需合并的文本组检查合并后内容 |
| 续表内容与结构 | 不计入总分；MPDocBench 原生表单列 | 本配置无此项 | `merged_table_teds`／TEDS-S ↑、`merged_table_edit` ↓ | 对 GT 标记需合并的表格组检查合并后内容及结构 |
| 图片定位 | 不计入总分；MPDocBench 原生表单列 | 本配置无此项 | `figure_f1` ↑ | 图像页码和区域位置匹配的精确率／召回率 F1 |
| 文本续接关系 | 不计入总分；MPDocBench 原生表单列 | 本配置无此项 | `text_relation_f1` ↑ | 预测是否正确合并文本关系，另列同页／跨页分项 |
| 表格续接关系 | 不计入总分；MPDocBench 原生表单列 | 本配置无此项 | `table_relation_f1` ↑ | 预测是否正确合并表格关系，另列同页／跨页分项 |

## 总分规则

| 项目 | AgentBuilder 自定义总分 | OmniDocBench 官方 Overall | MPDocBench 当前报告 |
| --- | --- | --- | --- |
| 总分公式 | 0.3×OmniDocBench 文本准确率＋0.3×OmniDocBench 普通表格 TEDS＋0.3×OmniDocBench 顺序准确率＋0.1×页面自定义 title | （文本准确率＋普通表格 TEDS＋FormulaCDM）÷3 | （文本准确率＋合并文本准确率＋FormulaCDM＋表格 TEDS＋合并表格 TEDS＋FigureF1＋顺序准确率＋HeadTEDS）÷8 |
| 公式／图像／跨页是否计入上述总分 | 不单独计入；合并改变文本／表格匹配时可能间接影响基础分项 | FormulaCDM 计入；顺序和自定义 title 不计入 | 八项官方任务计入；关系 F1 和自定义 title 单列 |
| 缺失分项 | 对实际可用分项的权重重新归一化；已计算为 0 的分项仍参与 | 三项必须齐全，缺 CDM 则留空 | 八项必须齐全；编辑距离转换为 1−距离，已计算为 0 的分项保留 |
| 本批状态 | 沿用已有 OmniDocBench 分项与页面 title | 主榜复用冻结匹配补评 FormulaCDM 后计算 Overall | 主榜补评 CDM 后计算八项 Overall；旧同名加权分排除于正式榜 |

例如 AgentBuilder 的所有分项齐全时，公式和 HeadTEDS 即使变化，也不会直接进入其加权总分。
MPDocBench 标题树改善会影响其官方 Overall，不会直接改变 AgentBuilder，因为 AgentBuilder 不使用 MPDocBench 的匹配结果；两份报告应分别解读。同一预测变化若也影响 OmniDocBench 的文本／顺序，则可能改变 AgentBuilder。

## 自定义 title 的内部细则

| 步骤 | 当前实现 |
| --- | --- |
| 标题提取 | 读取 Markdown 的 1–6 级 ATX 标题 |
| 内容清洗 | 去除 Unicode 空白、标点和符号 |
| 内容相似度 | 1−Levenshtein 距离÷较长标题长度 |
| 标题配对 | 所有 GT／预测标题对按内容相似度降序，贪心一对一配对 |
| 层级处理 | GT 层级整体平移到从 1 开始；预测层级按实际出现层级压缩空档 |
| 计分 | （0.7×匹配内容相似度之和＋0.3×层级一致的匹配对数）÷max(GT 标题数，预测标题数) |
| 漏识别／误识别 | 未匹配项通过分母计入扣分；只有一边有标题时得 0 |
| 两边均无标题 | 返回空值，该单位不参加 title 均值 |

title 不是 HeadTEDS，也没有额外发明标题漏识别率、误识别率等独立指标。

## 聚合与比较单位

| 项目 | OmniDocBench 后端 | MPDocBench 后端 |
| --- | --- | --- |
| 当前样本 | 597 个页面 | 81 篇文档 |
| 匹配范围 | 页面内 | 整篇文档内，另评合并关系 |
| 编辑距离汇总 | 页内总编辑次数÷页内总较长字符串长度，再对有效页面平均 | 文档内同样按长度汇总，再对有效文档平均 |
| 表格 TEDS／TEDS-S | 对进入该指标的匹配表格样本平均 | 对进入该指标的匹配普通表／合并表样本分别平均 |
| 自定义 title | 有效页面的 title 平均，进入 AgentBuilder | 旧文档 title 可作溯源诊断，不进入 AgentBuilder 或原生 HeadTEDS |
| HeadTEDS／FigureF1 | 本配置未评 | 对进入对应指标的文档分数平均 |
| 关系 F1 | 本配置未评 | 总体取文档 macro F1；同页／跨页分项只对存在对应关系的文档平均；原始产物还保存 micro F1 |

同名指标共享基础思路，但匹配结果和聚合单位不同，不能把两列分数当成相同分母直接排名。
当前 `standard`／`legacy` 只改变预测前处理，不改变上表权重，也不控制是否计算 title。日常不要求双跑；legacy 组合保留给历史复现或明确对照。
129 篇历史集使用 `legacy_compat`，其分项、自定义 title 和历史加权分单独保留，不进入三个正式榜。历史兼容评测器与 legacy 前处理开关仍相互独立。

## 三个榜的产物与旧分数隔离

每个汇总目录的 `summary.md` 作为入口，链接以下三套独立产物：

| 榜单 | Markdown／CSV／JSON 路径 | 纳入条件 |
| --- | --- | --- |
| AgentBuilder | `leaderboards/AgentBuilder/summary.{md,csv,json}` | 基础分项来源为 OmniDocBench，title 来自同批页面 |
| OmniDocBench | `leaderboards/OmniDocBench/summary.{md,csv,json}` | OmniDocBench 原生指标，保留 CDM／官方 Overall 的缺失状态 |
| MPDocBench | `leaderboards/MPDocBench/summary.{md,csv,json}` | MPDocBench 原生文档及跨页指标，不使用 AgentBuilder 代替其官方总分 |

`legacy_compat` 历史兼容结果另列。旧 MPDocBench／历史 JSON 即使保留 `agentbuilder_overall` 字段，也只能作为旧产物溯源，不能按同名字段直接并入 AgentBuilder 榜。已有清洗对照仍按实际处理策略分组保留，不能把不同输入策略混排。

独立图表内容专项尚未实现；后续需对应的已审核 GT 和可适配模型内容，同一输入计算一次并附加三个榜，基础总分保持原定义。只有定位框／图注不足以评图内文字或数据；GT 已具备、任务已运行但模型无内容时按漏识别处理。完整规则见 [图表专项](dataset-evaluation-design.md#3-图表专项)。

实现依据：[附加分项与总分](../src/doc_parse_bench/metrics.py)、[指标开关与 title 聚合](../src/doc_parse_bench/backends/runner.py)、[OmniDocBench 指标](../vendor/OmniDocBench/src/metrics/cal_metric.py)、[MPDocBench 指标](../vendor/Qwen-Doc/MPDocBench/metrics/cal_metric.py)。
