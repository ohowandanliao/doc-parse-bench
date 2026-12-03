"""Present the verified 20261103 results without rerunning inference or scoring.

Usage: .venv/bin/python experiments/20261103/summarize_results.py
Obsolete generated summaries are removed; source reports stay in place.
The shareable report is also written to docs/评测结果汇总.md.
"""

import csv
import hashlib
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

from doc_parse_bench.io import read_json, sha256, write_json
from doc_parse_bench.leaderboards import (
    AGENTBUILDER_COLUMNS,
    HISTORICAL_COLUMNS,
    MP_COLUMNS,
    OMNI_COLUMNS,
)
from doc_parse_bench.metrics import normalize_report_metrics

PROJECT = Path(__file__).resolve().parents[2]
BUNDLE = PROJECT / "artifacts/runs/results-only-20261103"
OUTPUT = PROJECT / "artifacts/results"
PUBLIC_REPORT = PROJECT / "docs/评测结果汇总.md"
LABELS = {
    "mineru31": "MinerU 3.1",
    "mineru4_standard": "MinerU 4.x 标准版",
    "mineru4_advanced": "MinerU 4.x 高级版",
    "logics_single": "Logics 单页",
    "logics_3page": "Logics 三页",
    "oxr": "OXR",
    "NaviDC-OCR": "NaviDC-OCR",
    "OvisOCR2": "OvisOCR2",
    "Unlimited-OCR-2": "Unlimited-OCR-2",
}
MINERU = ("mineru31", "mineru4_standard", "mineru4_advanced")
MARKER = "<!-- docbench:results-entry -->"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def key(row):
    return (
        int(row["dataset_documents"]),
        row["model"],
        row["backend"],
        row["preprocessing_profile"],
    )


def collect():
    """Check all sources against the frozen inventory and existing score ledger."""
    index = read_json(BUNDLE / "combined/sources.json")
    ledger = read_json(BUNDLE / "combined/all-scores.json")
    previous = {key(row): row for row in ledger}
    require(len(previous) == len(ledger) == 66, "Expected 66 unique source reports")
    rows, catalog, seen = [], [], set()
    identities = defaultdict(set)
    metric_keys = set(AGENTBUILDER_COLUMNS + OMNI_COLUMNS + MP_COLUMNS + HISTORICAL_COLUMNS)
    for item in index["sources"]:
        report = Path(item["report"])
        for name, field in (
            ("metrics.json", "metrics_sha256"),
            ("provenance.json", "provenance_sha256"),
        ):
            require(sha256(report / name) == item[field], f"Source changed: {report / name}")
        prov = read_json(report / "provenance.json")
        backend, profile = item["backend"], item["profile"]
        require(prov["backend"] == backend, f"Backend mismatch: {report}")
        require(prov["preprocessing"]["profile"] == profile, f"Profile mismatch: {report}")
        require(prov["gt_sha256"] == item["gt_sha256"], f"GT mismatch: {report}")
        identities[(int(item["dataset"]), backend)].add(
            json.dumps(prov["gt_sha256"], sort_keys=True)
        )
        bucket = "history" if item["dataset"] == "129" or profile == "legacy" else "current"
        row = {
            "dataset_documents": int(item["dataset"]),
            "model": item["model"],
            "model_display_name": model_label(item["model"]),
            "treatment": treatment_label(item["model"]),
            "backend": backend,
            "preprocessing_profile": profile,
            "expected": prov["expected"],
            "provided": prov["provided"],
            **normalize_report_metrics(read_json(report / "metrics.json"), backend),
            "source_report": report.relative_to(PROJECT).as_posix(),
        }
        identity = key(row)
        require(identity not in seen and identity in previous, f"Unexpected report: {identity}")
        seen.add(identity)
        old = previous[identity]
        require(all(row.get(k) == old.get(k) for k in metric_keys), f"Score changed: {identity}")
        require(
            all(row[k] == old[k] for k in ("expected", "provided")), f"Coverage changed: {identity}"
        )
        rows.append(row)
        catalog.append(
            {
                "section": bucket,
                **{
                    k: row[k]
                    for k in (
                        "dataset_documents",
                        "model",
                        "model_display_name",
                        "treatment",
                        "backend",
                        "preprocessing_profile",
                        "expected",
                        "provided",
                        "source_report",
                    )
                },
                "metrics_sha256": item["metrics_sha256"],
                "provenance_sha256": item["provenance_sha256"],
                "evaluator_commit": prov.get("commit"),
                "teds_solver": prov.get("teds_solver"),
                "cdm_enabled": prov.get("cdm_enabled"),
                "figure_enabled": prov.get("figure_enabled"),
                "relation_metrics_enabled": prov.get("relation_metrics_enabled"),
                "preprocessing": prov["preprocessing"],
            }
        )
    require(seen == set(previous), "Missing source reports")
    require(all(len(v) == 1 for v in identities.values()), "Mixed GT versions")
    require("MinerU" not in {r["model"] for r in rows}, "Old MinerU baseline included")
    require(
        all(r.get("agentbuilder_overall") is None for r in rows if r["backend"] != "OmniDocBench"),
        "Invalid AgentBuilder source",
    )
    for backend in ("OmniDocBench", "MPDocBench"):
        expected_gt = json.dumps(sha256(BUNDLE / "gt81" / backend / "gt.json"))
        require(identities[(81, backend)] == {expected_gt}, f"Frozen GT changed: {backend}")
    return sorted(rows, key=key), catalog


def apply_official_completion(rows, catalog):
    pointer = OUTPUT / "official-completion.json"
    if not pointer.is_file():
        return rows, catalog
    reference = read_json(pointer)
    manifest_path = PROJECT / reference["manifest"]
    require(sha256(manifest_path) == reference["manifest_sha256"], "CDM manifest changed")
    manifest = read_json(manifest_path)
    require(
        manifest["source_inventory_sha256"] == sha256(BUNDLE / "combined/sources.json"),
        "CDM base source inventory changed",
    )
    indexed = {key(r): r for r in rows}
    catalogs = {key(r): r for r in catalog}
    seen = set()
    for item in manifest["reports"]:
        identity = key(item)
        require(identity not in seen, "Duplicate CDM completion")
        seen.add(identity)
        base = indexed[identity]
        require(
            base["dataset_documents"] == 81 and base["preprocessing_profile"] == "standard",
            "CDM completion must only replace the current main reports",
        )
        require(item["source_report"] == base["source_report"], "CDM source report changed")
        report = PROJECT / item["completed_report"]
        require(sha256(report / "metrics.json") == item["metrics_sha256"], "CDM metrics changed")
        require(
            sha256(report / "provenance.json") == item["provenance_sha256"],
            "CDM provenance changed",
        )
        provenance = read_json(report / "provenance.json")
        completion = provenance["completion"]
        original = PROJECT / base["source_report"]
        require(
            completion["source_metrics_sha256"] == sha256(original / "metrics.json")
            and completion["source_provenance_sha256"] == sha256(original / "provenance.json"),
            "CDM base report changed",
        )
        matches = PROJECT / completion["formula_matches"]
        require(sha256(matches) == completion["formula_matches_sha256"], "Formula matching changed")
        metrics = normalize_report_metrics(read_json(report / "metrics.json"), base["backend"])
        allowed = {"formula_cdm", "omnidocbench_overall", "mpdocbench_overall"}
        metric_keys = set(AGENTBUILDER_COLUMNS + OMNI_COLUMNS + MP_COLUMNS)
        require(
            all(metrics.get(name) == base.get(name) for name in metric_keys - allowed),
            "CDM completion changed a non-CDM score",
        )
        original_provenance = read_json(original / "provenance.json")
        require(
            all(
                provenance[name] == original_provenance[name]
                for name in (
                    "backend",
                    "expected",
                    "provided",
                    "gt_sha256",
                    "prediction_sha256",
                    "preprocessing",
                )
            ),
            "CDM completion changed coverage or inputs",
        )
        require(
            metrics.get("formula_cdm") is not None and provenance["complete_official_score"],
            "CDM completion is incomplete",
        )
        indexed[identity] = {**base, **metrics, "source_report": item["completed_report"]}
        catalogs[identity] = {
            **catalogs[identity],
            "base_source_report": base["source_report"],
            "source_report": item["completed_report"],
            "metrics_sha256": item["metrics_sha256"],
            "provenance_sha256": item["provenance_sha256"],
            "cdm_enabled": True,
            "completion": completion,
        }
    require(len(seen) == 30, "Expected CDM completion for all 30 current reports")
    return [indexed[key(r)] for r in rows], [catalogs[key(r)] for r in catalog]


def link(path, target, label):
    relative = os.path.relpath(target, path.parent).replace(os.sep, "/")
    return f"[{label}](<{relative}>)"


def value(item):
    return "—" if item is None else f"{item:.4f}" if isinstance(item, float) else str(item)


def table(headers, rows):
    return [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *["| " + " | ".join(value(v) for v in row) + " |" for row in rows],
    ]


def write_page(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_scores(directory, rows):
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "scores.json", rows)
    with (directory / "scores.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def model_label(model):
    return LABELS[model.split("+")[0]]


def treatment_label(model):
    return {"": "原始", "rules": "纯规则", "vlm": "规则＋DeepSeek Flash"}[model.partition("+")[2]]


def source_link(path, row):
    return link(path, PROJECT / row["source_report"] / "report.md", "原报告")


def write_current(rows):
    omni = [r for r in rows if r["backend"] == "OmniDocBench"]
    mp = [r for r in rows if r["backend"] == "MPDocBench"]
    cdm_complete = all(r.get("formula_cdm") is not None for r in rows)
    specifications = (
        (
            "AgentBuilder",
            omni,
            [
                ("总分 ↑", "agentbuilder_overall"),
                ("文本准确率 ↑", "text_accuracy"),
                ("表格 TEDS ↑", "table_teds"),
                ("顺序准确率 ↑", "reading_order_accuracy"),
                ("title ↑", "title"),
                ("表格 TEDS-S ↑", "table_teds_s"),
                ("公式编辑距离 ↓", "formula_edit"),
            ],
            "仅使用 Omni 页面分项；文本／表格 TEDS／顺序／title 权重为 0.3／0.3／0.3／0.1。"
            "TEDS-S 与公式为补充分项，不进入该总分。按既有总分排序。",
        ),
        (
            "OmniDocBench",
            omni,
            [
                ("文本编辑距离 ↓", "text_edit"),
                ("表格编辑距离 ↓", "table_edit"),
                ("表格 TEDS ↑", "table_teds"),
                ("表格 TEDS-S ↑", "table_teds_s"),
                ("顺序编辑距离 ↓", "reading_order_edit"),
                ("公式编辑距离 ↓", "formula_edit"),
                ("公式 CDM ↑", "formula_cdm"),
                ("官方 Overall", "omnidocbench_overall"),
            ],
            "按页原生指标；官方 Overall 使用文本准确率、表格 TEDS 与 FormulaCDM 的等权平均。"
            if cdm_complete
            else "按页原生指标；FormulaCDM 未计算，官方 Overall 留空，不按自定义总分排名。",
        ),
        (
            "MPDocBench",
            mp,
            [
                ("官方 Overall ↑", "mpdocbench_overall"),
                ("文本编辑距离 ↓", "text_edit"),
                ("合并文本编辑距离 ↓", "merged_text_edit"),
                ("表格编辑距离 ↓", "table_edit"),
                ("表格 TEDS ↑", "table_teds"),
                ("合并表格 TEDS ↑", "merged_table_teds"),
                ("公式编辑距离 ↓", "formula_edit"),
                ("公式 CDM ↑", "formula_cdm"),
                ("顺序编辑距离 ↓", "reading_order_edit"),
            ],
            "按文档原生指标；官方 Overall 使用八项任务相似度的等权平均，关系 F1 单列。",
        ),
    )
    for name, selected, columns, description in specifications:
        path = OUTPUT / "current" / f"{name}.md"
        selected = sorted(
            selected,
            key=lambda r: (
                -(r["agentbuilder_overall"] or 0) if name == "AgentBuilder" else 0,
                r["model"],
            ),
        )
        lines = [
            f"# {name} · 81 篇既有结果",
            "",
            description,
            "",
            "9 个原始模型／推理配置＋6 个 MinerU 派生配置，共 15 项，统一取历史清洗关闭（standard）的结果。"
            "这是现有输入口径的快照，严格图表附加内容隔离尚未实现。",
            "",
            "[返回结果入口](../README.md) · [全部分项 CSV](scores.csv) · [JSON](scores.json)",
            "",
        ]
        lines += table(
            [
                "模型",
                "处理",
                "已提供／应有页数" if name != "MPDocBench" else "文档数",
                *[label for label, _ in columns],
                "来源",
            ],
            [
                [
                    model_label(r["model"]),
                    treatment_label(r["model"]),
                    f"{r['provided']}/{r['expected']}",
                    *[r.get(k) for _, k in columns],
                    source_link(path, r),
                ]
                for r in selected
            ],
        )
        if name == "MPDocBench":
            structural = [
                ("HeadTEDS ↑", "head_teds"),
                ("FigureF1 ↑", "figure_f1"),
                ("文本关系 F1 ↑", "text_relation_f1"),
                ("跨页文本关系 F1 ↑", "text_relation_cross_page_f1"),
                ("表格关系 F1 ↑", "table_relation_f1"),
                ("跨页表格关系 F1 ↑", "table_relation_cross_page_f1"),
            ]
            lines += ["", "结构与关系分项（FigureF1 只评位置，不是图表内容分）：", ""]
            lines += table(
                ["模型", "处理", *[label for label, _ in structural]],
                [
                    [
                        model_label(r["model"]),
                        treatment_label(r["model"]),
                        *[r.get(k) for _, k in structural],
                    ]
                    for r in selected
                ],
            )
            lines += [
                "",
                ("CDM 已补评；" if cdm_complete else "CDM 未计算；")
                + "TEDS-S、合并表格编辑距离和同页关系等完整分项保留在 CSV／JSON。"
                "81/81 只表示文档文件齐全，UOCR2 文档内部仍缺 57 页。",
            ]
        lines += [
            "",
            "MinerU 3.1：83 个空表正文块，部分表格已跨页合并；594/597 的缺页为三个空白尾页。"
            "UOCR2：540/597 页，缺 57 页按空预测处理。Logics：有重复输出且未保存图像坐标。"
            "输出标签不能替代未提供的服务推理配置。",
        ]
        write_page(path, lines)


def write_experiments(all_rows):
    path = OUTPUT / "experiments/mineru-compose.md"
    selected = [
        r
        for r in all_rows
        if r["dataset_documents"] == 81
        and r["preprocessing_profile"] == "standard"
        and r["backend"] == "OmniDocBench"
    ]
    selected.sort(key=lambda r: (-(r["agentbuilder_overall"] or 0), r["model"]))
    originals = {r["model"]: r["agentbuilder_overall"] for r in selected if "+" not in r["model"]}
    lines = [
        "# 81 篇：模型与处理方案统一对比",
        "",
        "其他模型与 MinerU 3.1／4.x 各版本、纯规则／规则＋VLM 放在一起比较，共 15 个配置。"
        "统一使用 81 篇／597 页，关闭 legacy 清洗；129 篇的旧口径结果另列。",
        "",
        "## 分数结论",
        "",
    ]
    for_summary = [
        r
        for r in all_rows
        if r["dataset_documents"] == 81 and r["preprocessing_profile"] == "standard"
    ]
    cdm_complete = all(r.get("formula_cdm") is not None for r in for_summary)
    best_rows = []
    for label, backend, metric, higher in (
        ("AgentBuilder 总分 ↑", "OmniDocBench", "agentbuilder_overall", True),
        ("Omni 表格 TEDS ↑", "OmniDocBench", "table_teds", True),
        ("MP 表格 TEDS ↑", "MPDocBench", "table_teds", True),
        ("Omni 公式编辑距离 ↓", "OmniDocBench", "formula_edit", False),
        ("MP 文本编辑距离 ↓", "MPDocBench", "text_edit", False),
        ("MP 阅读顺序编辑距离 ↓", "MPDocBench", "reading_order_edit", False),
        ("MP 标题树 HeadTEDS ↑", "MPDocBench", "head_teds", True),
    ):
        candidates = [
            r for r in for_summary if r["backend"] == backend and r.get(metric) is not None
        ]
        best = min(
            candidates,
            key=lambda r: (-r[metric] if higher else r[metric], "+" in r["model"], r["model"]),
        )
        best_rows.append(
            [label, model_label(best["model"]), treatment_label(best["model"]), best[metric]]
        )
    lines += table(["分项", "最佳模型", "处理", "分数"], best_rows)
    lines += [
        "",
        "同分时优先列原始输出。AgentBuilder 总分使用其既有权重，不代表 Omni／MP 的官方总分。"
        "这批规则／VLM 处理的主要收益在标题结构，文本和顺序多有下降，适合按目标选择。",
        "",
        "## Overall（AgentBuilder 总分，越高越好）",
        "",
        "沿用已有公式：文本准确率 30%＋表格 TEDS 30%＋顺序准确率 30%＋title 10%。",
        "",
    ]
    lines += table(
        ["模型", "处理", "Overall ↑", "相对同模型原始", "已提供／应有页数"],
        [
            [
                model_label(r["model"]),
                treatment_label(r["model"]),
                r["agentbuilder_overall"],
                f"{r['agentbuilder_overall'] - originals[r['model'].split('+')[0]]:+.4f}"
                if "+" in r["model"]
                else "—",
                f"{r['provided']}/{r['expected']}",
            ]
            for r in selected
        ],
    )
    lines += [
        "",
        "[AgentBuilder 全部分项](../current/AgentBuilder.md) · "
        "[OmniDocBench 分项](../current/OmniDocBench.md) · [MPDocBench 分项](../current/MPDocBench.md)",
        "",
        "[全部 15 个配置 CSV](../current/scores.csv) · [JSON](../current/scores.json) · "
        "[129 篇与历史对照](../history/README.md)",
        "",
        (
            "Omni 与 MP 的官方 Overall 已随 CDM 补评完成。"
            if cdm_complete
            else "Omni 官方 Overall 因未计算 FormulaCDM 而留空；MP 官方 Overall 同样需要完整八项。"
        )
        + "上表 Overall 只指 AgentBuilder，各评测器的官方总分在分项表中展示。",
        "",
        "三个原始配置的 AgentBuilder 均高于对应规则／VLM 结果；VLM 的部分 HeadTEDS 有提升，"
        "不能据此概括为所有维度都有收益。结构组合会重新组装输出，部分原生续接没有沿用。",
        "",
        "**关闭 legacy 不等于去掉原输出中的 detail 内容；严格图表附加内容隔离尚未实现。** "
        "MinerU 3.1 的部分表格已跨页合并，83 个表格块正文为空；UOCR2 缺 57 页；"
        "Logics 有重复输出且未保存图像坐标。分数沿用已保存输出，不补造内容。",
        "",
        link(
            path,
            PROJECT / "artifacts/runs/compose-20261103/audit-subagent/audit.md",
            "组合来源审计",
        ),
    ]
    write_page(path, lines)


def write_history(rows):
    path = OUTPUT / "history/README.md"
    old = [r for r in rows if r["dataset_documents"] == 129]
    lines = [
        "# 历史与前处理对照",
        "",
        "[返回结果入口](../README.md) · [历史全部分项 CSV](scores.csv) · [JSON](scores.json)",
        "",
        "129 篇旧 GT 将部分图表转录为表格，尚未按新任务审核迁移。下列 6 份报告使用 legacy_compat；"
        "历史加权分不等于当前 AgentBuilder 榜，也不能与 81 篇成绩混排。",
        "",
    ]
    columns = [
        ("历史加权分 ↑", "historical_weighted_overall"),
        ("文本准确率 ↑", "text_accuracy"),
        ("表格 TEDS ↑", "table_teds"),
        ("表格 TEDS-S ↑", "table_teds_s"),
        ("顺序准确率 ↑", "reading_order_accuracy"),
        ("title ↑", "title"),
        ("公式编辑距离 ↓", "formula_edit"),
    ]
    lines += table(
        ["模型", "历史清洗", *[label for label, _ in columns], "来源"],
        [
            [
                model_label(r["model"]),
                "开" if r["preprocessing_profile"] == "legacy" else "关",
                *[r.get(k) for _, k in columns],
                source_link(path, r),
            ]
            for r in old
        ],
    )
    lines += [
        "",
        "81 篇也保留了 15 个原始／派生配置的 legacy 清洗结果，共 30 份原生报告。"
        "它们用于旧前处理对照；主榜只取统一关闭清洗的一组。"
        "清洗不会开启模型 chart_analysis，也不能产生不存在的图表内容。",
        "",
        "更早的旧 MinerU 及 P2T／标题规则复现仅留作溯源，来源目录没有删除：",
        "",
        "- " + link(path, PROJECT / "artifacts/runs/legacy/comparison", "129 篇历史逐列对账"),
        "- "
        + link(
            path, PROJECT / "artifacts/validation/legacy-opensource", "旧开源 MinerU 未完全复现记录"
        ),
        "- " + link(path, PROJECT / "artifacts/benchmark/baseline", "早期四模型原始报告"),
        "",
        "旧汇总 Markdown 已撤下，原文按原路径与哈希保存在 `retired-summaries.json`，"
        "其中旧命名不能作为当前指标定义。原始 metrics、逐样本分数、provenance 和日志仍在原处。",
    ]
    write_page(path, lines)


def write_consolidated(rows):
    """Export all verified result groups into one self-contained Markdown file."""
    current = [
        r for r in rows if r["dataset_documents"] == 81 and r["preprocessing_profile"] == "standard"
    ]
    omni = sorted(
        (r for r in current if r["backend"] == "OmniDocBench"),
        key=lambda r: (-(r["agentbuilder_overall"] or 0), r["model"]),
    )
    order = {r["model"]: i for i, r in enumerate(omni)}
    cdm_complete = all(r.get("formula_cdm") is not None for r in current)
    lines = [
        "# 文档解析评测结果汇总",
        "",
        "结果批次：2026-11-03。基于已保存的模型输出和评分报告整理，分数保留四位小数。",
        "",
        "GT 为该批次冻结的旧标注；2026-11-11 已切换活动 GT，本页历史成绩不适用于新标注。"
        "批次专用复现代码在 `experiments/20261103/`。",
        "",
        "2026-11-09 新增 [AgentBuilder-v2 与旧版复测](../artifacts/results/agentbuilder-v2/summary.md)："
        "同批 15 个配置的旧 title、原生 HeadTEDS 及旧综合分均已复算一致；"
        "v2 用全文 TitleTree-v2 替换页面 title。"
        "[方法、完整案例和新版结果](标题评分复核_结合完整FastGPT与pdf2text代码_20261109.md)另列，以下表格保留原定义。",
        "",
        "本页汇总客户 PDF 自建评测集上的结果：主评测为 **81 篇／597 页、15 个模型与处理配置**，"
        "同时列出 129 篇历史结果及 81 篇历史清洗对照。"
        "全部结果表均在本页，可单独分享；分数适用于这批自建数据，不代表公开基准原始测试集成绩。",
        "",
        "分数使用 0–1；↑ 越高越好，↓ 越低越好，— 表示未计算或无适用值。"
        + (
            "2026-11-06 已使用原报告保存的公式匹配对补评 CDM，计算 Omni 与 MP 的官方 Overall；"
            "其余分项沿用原值。"
            if cdm_complete
            else "本批未计算 FormulaCDM，Omni 与 MP 的官方 Overall 均留空。"
        ),
        "",
        "## 81 篇主评测",
        "",
        "同一组 15 个配置，统一关闭 legacy 清洗；各表按 AgentBuilder 总分降序排列。"
        "OmniDocBench 与 MPDocBench 按各自官方榜单列项展示。",
        "",
        "输入说明：MinerU 3.1 缺三个空白尾页，部分表格已跨页合并且有 83 个空表正文块；"
        "Unlimited-OCR-2 缺 57 页，按空预测评分；Logics 有重复输出且缺图像坐标。"
        "standard 仍可能保留 `visual_details`，严格图表附加内容隔离尚未实现；FigureF1 仅评位置。",
        "",
        "MinerU 表格分差说明：3.1 交付输出提前合并了部分跨页表格，按页评分出现续页空表与首页整表错位。"
        "3.1→4.x 高级版 Omni TEDS 的 0.3200 增量中，0.2640 来自 87 个旧空匹配恢复（82.5%）；"
        "该分差包含输出分页差异。",
        "",
    ]

    def add_table(heading, selected, columns, description):
        lines.extend([heading, ""])
        if description:
            lines.extend([description, ""])
        lines.extend(
            table(
                ["模型", "处理", *[label for label, _ in columns]],
                [
                    [
                        model_label(r["model"]),
                        treatment_label(r["model"]),
                        *[r.get(k) for _, k in columns],
                    ]
                    for r in selected
                ],
            )
        )
        lines.append("")

    def add_boards(selected, heading_prefix, *, official_columns=False):
        page_rows = sorted(
            (r for r in selected if r["backend"] == "OmniDocBench"),
            key=lambda r: order[r["model"]],
        )
        document_rows = sorted(
            (r for r in selected if r["backend"] == "MPDocBench"),
            key=lambda r: order[r["model"]],
        )
        require(len(page_rows) == len(document_rows) == 15, "Incomplete report tables")
        originals = {
            r["model"]: r["agentbuilder_overall"] for r in page_rows if "+" not in r["model"]
        }
        page_rows = [
            {
                **r,
                "coverage": f"{r['provided']}/{r['expected']}",
                "overall_delta": f"{r['agentbuilder_overall'] - originals[r['model'].split('+')[0]]:+.4f}"
                if "+" in r["model"]
                else "—",
            }
            for r in page_rows
        ]
        if official_columns:
            add_table(
                f"{heading_prefix} AgentBuilder",
                page_rows,
                [
                    ("提供／应有页数", "coverage"),
                    ("总分 ↑", "agentbuilder_overall"),
                    ("文本准确率 ↑", "text_accuracy"),
                    ("表格 TEDS ↑", "table_teds"),
                    ("顺序准确率 ↑", "reading_order_accuracy"),
                    ("页面 title ↑", "title"),
                ],
                "总分＝文本准确率 30%＋表格 TEDS 30%＋顺序准确率 30%＋页面 title 10%，"
                "均来自同批 Omni 页面评分。",
            )
            add_table(
                f"{heading_prefix} OmniDocBench",
                page_rows,
                [
                    ("Overall ↑", "omnidocbench_overall"),
                    ("Text Edit ↓", "text_edit"),
                    ("Formula CDM ↑", "formula_cdm"),
                    ("Table TEDS ↑", "table_teds"),
                    ("Table TEDS-S ↑", "table_teds_s"),
                    ("Read Order Edit ↓", "reading_order_edit"),
                ],
                None,
            )
            add_table(
                f"{heading_prefix} MPDocBench",
                document_rows,
                [
                    ("Overall ↑", "mpdocbench_overall"),
                    ("Text Edit ↓", "text_edit"),
                    ("Truncated Text Edit ↓", "merged_text_edit"),
                    ("Formula CDM ↑", "formula_cdm"),
                    ("Table TEDS ↑", "table_teds"),
                    ("Truncated Table TEDS ↑", "merged_table_teds"),
                    ("Figure F1 ↑", "figure_f1"),
                    ("Read Order Edit ↓", "reading_order_edit"),
                    ("Heading TEDS ↑", "head_teds"),
                ],
                None,
            )
            return
        add_table(
            f"{heading_prefix} AgentBuilder 总分与组成",
            page_rows,
            [
                ("提供／应有页数", "coverage"),
                ("总分 ↑", "agentbuilder_overall"),
                ("相对同模型原始", "overall_delta"),
                ("文本准确率 ↑", "text_accuracy"),
                ("表格 TEDS ↑", "table_teds"),
                ("顺序准确率 ↑", "reading_order_accuracy"),
                ("页面 title ↑", "title"),
            ],
            "总分沿用本工程固定权重；相对变化使用同一清洗设置下的原始输出作为基准。",
        )
        add_table(
            f"{heading_prefix} OmniDocBench 页面分项",
            page_rows,
            [
                ("文本编辑距离 ↓", "text_edit"),
                ("表格编辑距离 ↓", "table_edit"),
                ("表格 TEDS ↑", "table_teds"),
                ("表格 TEDS-S ↑", "table_teds_s"),
                ("顺序编辑距离 ↓", "reading_order_edit"),
                ("公式编辑距离 ↓", "formula_edit"),
                ("公式 CDM ↑", "formula_cdm"),
                ("官方 Overall", "omnidocbench_overall"),
            ],
            "本表仅对应 legacy 清洗开启的历史快照，未补评 FormulaCDM，因此本组 Overall 留空。"
            + ("上方主评测的 15 个配置已补齐 CDM 和官方 Overall。" if cdm_complete else ""),
        )
        add_table(
            f"{heading_prefix} MPDocBench 内容与阅读顺序",
            document_rows,
            [
                ("文本编辑距离 ↓", "text_edit"),
                ("合并文本编辑距离 ↓", "merged_text_edit"),
                ("表格编辑距离 ↓", "table_edit"),
                ("表格 TEDS ↑", "table_teds"),
                ("合并表格 TEDS ↑", "merged_table_teds"),
                ("公式编辑距离 ↓", "formula_edit"),
                ("顺序编辑距离 ↓", "reading_order_edit"),
            ],
            "本表为 legacy 历史快照，未补评 FormulaCDM；各配置文档文件均为 81/81，"
            "实际页面覆盖见本附录的 AgentBuilder 表。",
        )
        add_table(
            f"{heading_prefix} MPDocBench 补充表格指标",
            document_rows,
            [
                ("表格 TEDS-S ↑", "table_teds_s"),
                ("合并表格编辑距离 ↓", "merged_table_edit"),
                ("合并表格 TEDS-S ↑", "merged_table_teds_s"),
            ],
            "补充普通表的纯结构分，以及续表的内容与纯结构分。",
        )
        add_table(
            f"{heading_prefix} MPDocBench 标题树与图片定位",
            document_rows,
            [
                ("HeadTEDS ↑", "head_teds"),
                ("FigureF1 ↑", "figure_f1"),
            ],
            "HeadTEDS 与页面 title 分别计分；FigureF1 不衡量图内文字或数据提取。",
        )
        add_table(
            f"{heading_prefix} MPDocBench 续接关系",
            document_rows,
            [
                ("文本关系 F1 ↑", "text_relation_f1"),
                ("同页文本 F1 ↑", "text_relation_same_page_f1"),
                ("跨页文本 F1 ↑", "text_relation_cross_page_f1"),
                ("表格关系 F1 ↑", "table_relation_f1"),
                ("同页表格 F1 ↑", "table_relation_same_page_f1"),
                ("跨页表格 F1 ↑", "table_relation_cross_page_f1"),
            ],
            "0.0000 保留为实际计分结果；无适用值使用 —。",
        )

    add_boards(current, "###", official_columns=True)
    lines.extend(
        [
            "## 129 篇历史评测",
            "",
            "这组使用 `legacy_compat` 历史兼容评测器。旧 GT 将部分图表转录为表格，"
            "尚未按新任务审核迁移；历史加权分与 81 篇 AgentBuilder 的定义不同，分别展示。"
            "“历史清洗”只表示预测前处理开关。",
            "",
        ]
    )
    old = [
        {**r, "cleaning": "开" if r["preprocessing_profile"] == "legacy" else "关"}
        for r in rows
        if r["dataset_documents"] == 129
    ]
    require(len(old) == 6, "Incomplete historical report")
    lines.extend(
        table(
            [
                "模型",
                "历史清洗",
                "历史加权分 ↑",
                "文本准确率 ↑",
                "表格编辑距离 ↓",
                "表格 TEDS ↑",
                "表格 TEDS-S ↑",
                "顺序准确率 ↑",
                "title ↑",
                "公式编辑距离 ↓",
            ],
            [
                [
                    model_label(r["model"]),
                    r["cleaning"],
                    *[
                        r.get(k)
                        for k in (
                            "historical_weighted_overall",
                            "text_accuracy",
                            "table_edit",
                            "table_teds",
                            "table_teds_s",
                            "reading_order_accuracy",
                            "title",
                            "formula_edit",
                        )
                    ],
                ]
                for r in old
            ],
        )
    )
    lines.extend(
        [
            "",
            "本表的历史加权分沿用来源报告中的 `historical_weighted_overall`；"
            "更早阶段的 `legacy_stage_overall` 属于另一聚合阶段，不并入本表。",
            "",
            "## 附录：81 篇历史清洗开启结果",
            "",
            "本附录保留同一组 15 个配置开启 legacy 清洗后的历史快照，沿用原分数，未补评 CDM／Overall。"
            "上方“81 篇主评测”为 standard 配置，CDM 与 Overall 的补评状态以上方主表为准。"
            "本附录行顺序与主榜一致，不参与主榜排序。",
            "",
            "<details>",
            "<summary>展开 legacy 历史对照（未补评 CDM／Overall）</summary>",
            "",
        ]
    )
    add_boards(
        [
            r
            for r in rows
            if r["dataset_documents"] == 81 and r["preprocessing_profile"] == "legacy"
        ],
        "### 历史对照 ·",
    )
    lines.extend(
        [
            "</details>",
            "",
            "## 来源核对与更新",
            "",
            "本页由 `experiments/20261103/summarize_results.py` 从已有评分报告生成。生成前检查每份报告的"
            " `metrics.json`、`provenance.json` 哈希、数据与后端对应的 GT 一致性、页面／文档覆盖，"
            "并将规范化分数与已保存总账逐项对账。此次汇总共核对 **66 份来源报告**："
            "81 篇主榜 30 份、81 篇 legacy 对照 30 份、129 篇历史结果 6 份。"
            "AgentBuilder 与 Omni 使用同批页面评分，不重复算作两次评分。",
            "",
            "| 冻结输入 | SHA-256 |",
            "| --- | --- |",
            f"| 来源清单 `combined/sources.json` | `{sha256(BUNDLE / 'combined/sources.json')}` |",
            f"| 分数总账 `combined/all-scores.json` | `{sha256(BUNDLE / 'combined/all-scores.json')}` |",
            "",
            "原始输入与逐样本评分保留在本地 `artifacts/`，该目录不随源码上传。"
            "本页只展示汇总统计与模型标签，不包含客户 PDF 正文或客户文件名。",
            "",
            "本地已有原始产物时，在项目根目录运行以下命令即可重新生成本页及分项文件；"
            "此命令整理已有分数，不调用模型或重新评分：",
            "",
            "```bash",
            ".venv/bin/python experiments/20261103/summarize_results.py",
            "```",
        ]
    )
    write_page(PUBLIC_REPORT, lines)


def retire_entries():
    """Remove obsolete summaries, preserving exact old text in one archive."""
    archive = OUTPUT / "history/retired-summaries.json"
    saved = read_json(archive) if archive.exists() else {}
    paths = [
        PROJECT / "artifacts/benchmark/baseline/summary.md",
        PROJECT / "artifacts/reports/evaluation-modes/summary.md",
        PROJECT / "artifacts/reports/standard-vs-legacy/summary.md",
        PROJECT / "artifacts/reports/standard-vs-legacy/comparison.md",
        *[
            PROJECT / "artifacts/runs" / name / "summary/summary.md"
            for name in ("standard", "legacy", "legacy-preprocessing", "compose-20261103")
        ],
        BUNDLE / "comparison.md",
        BUNDLE / "progress/summary.md",
        *[
            BUNDLE / name / "summary.md"
            for name in (
                "with-previous-81",
                "mineru81-summary",
                "mineru129-summary",
                "combined/81",
                "combined/129",
                "summary/81",
                "summary/129",
            )
        ],
        PROJECT / "artifacts/runs/compose-20261103/comparison.md",
        PROJECT / "artifacts/runs/compose-20261103/progress/summary.md",
        PROJECT / "artifacts/runs/compose-20261103/combined-81/summary.md",
    ]
    updates = []
    for path in paths:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        name = path.relative_to(PROJECT).as_posix()
        if not text.startswith(MARKER):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            saved.setdefault(name, {})[digest] = text
        require(name in saved, f"Missing archive before deleting old summary: {path}")
        updates.append(path)
    write_json(archive, saved)
    for path in updates:
        path.unlink()
    return len(saved)


def build_results():
    rows, catalog = collect()
    rows, catalog = apply_official_completion(rows, catalog)
    cdm_complete = (OUTPUT / "official-completion.json").is_file()
    buckets = {name: [] for name in ("current", "history")}
    sections = {
        (r["dataset_documents"], r["model"], r["backend"], r["preprocessing_profile"]): r["section"]
        for r in catalog
    }
    for row in rows:
        buckets[sections[key(row)]].append(row)
    require(
        {k: len(v) for k, v in buckets.items()} == {"current": 30, "history": 36},
        "Unexpected result partition",
    )
    configurations = set(LABELS) | {f"{m}+{t}" for m in MINERU for t in ("rules", "vlm")}
    require({r["model"] for r in buckets["current"]} == configurations, "Unexpected main models")
    for name, selected in buckets.items():
        export_scores(OUTPUT / name, selected)
    write_current(buckets["current"])
    write_experiments(rows)
    # The unified export contains all 15 configurations; remove the old subset exports.
    for suffix in ("csv", "json"):
        (OUTPUT / "experiments" / f"scores.{suffix}").unlink(missing_ok=True)
    write_history(rows)
    write_consolidated(rows)
    retired = retire_entries()
    write_json(OUTPUT / "catalog.json", catalog)
    write_json(
        OUTPUT / "verification.json",
        {
            "status": "complete",
            "source_reports": len(rows),
            "source_inventory_sha256": sha256(BUNDLE / "combined/sources.json"),
            "all_source_hashes_match": True,
            "all_normalized_scores_match_existing_ledger": not cdm_complete,
            "all_non_cdm_scores_match_existing_ledger": True,
            "cdm_completed_current_reports": 30 if cdm_complete else 0,
            "one_gt_per_dataset_and_backend": True,
            "source_report_counts": {name: len(selected) for name, selected in buckets.items()},
            "original_configurations": len(LABELS),
            "mineru_derived_configurations": 6,
            "main_entries_per_leaderboard": len(configurations),
            "old_mineru_excluded": True,
            "agentbuilder_only_from_omnidocbench": True,
            "retired_markdown_entries": retired,
            "evaluator_and_solver_counts": [
                {"backend": k[0], "commit": k[1], "solver": k[2], "reports": count}
                for k, count in Counter(
                    (r["backend"], r["evaluator_commit"], r["teds_solver"]) for r in catalog
                ).items()
            ],
            "strict_chart_content_isolation": False,
            "independent_chart_scorer_implemented": False,
            "inference_calls": 0,
            "evaluation_reruns": 0,
        },
    )
    path = OUTPUT / "README.md"
    write_page(
        path,
        [
            "# 评测结果",
            "",
            link(path, PUBLIC_REPORT, "单文档汇总（全部主榜、历史结果与清洗对照）"),
            "",
            "81 篇／597 页上，其他模型与 MinerU 各版本及处理方案放在一起对比；129 篇旧口径另列。"
            "分数来自自建数据，不是官方原始测试集榜单成绩。",
            "",
            "| 查看内容 | 入口 | 范围 |",
            "| --- | --- | --- |",
            "| Overall 对比 | [全部模型与处理方案](experiments/mineru-compose.md) | 15 个配置，按 AgentBuilder 总分排序 |",
            "| AgentBuilder | [全部分项](current/AgentBuilder.md) | 同 15 个配置 |",
            "| OmniDocBench | [页面原生分项](current/OmniDocBench.md) | 同 15 个配置 |",
            "| MPDocBench | [文档与跨页分项](current/MPDocBench.md) | 同 15 个配置 |",
            "| 历史 | [129 篇结果与 legacy 对照](history/README.md) | 独立口径，不入当前主榜 |",
            "",
            "主榜包含 MinerU 3.1、4.x 标准版、4.x 高级版、Logics 单页／三页、OXR、NaviDC-OCR、"
            "OvisOCR2、UOCR2，以及三款新 MinerU 的纯规则／规则＋VLM，共 15 个配置。最早的旧 MinerU 已排除。"
            "主榜统一采用历史清洗关闭（standard）的结果；"
            "模型名里的“标准版／高级版”是原输出标签，与清洗开关是两件事。",
            "",
            "**这是既有分数的整理快照。严格图表附加内容隔离尚未实现，standard 仍可能带有 visual_details。** "
            "当前没有独立图表内容分；MP 的 FigureF1 评位置。"
            + (
                "主榜已补评 FormulaCDM，两个官方 Overall 均已计算。"
                if cdm_complete
                else "Omni 未计算 FormulaCDM，官方 Overall 留空。"
            ),
            "",
            "已知输入限制：MinerU 3.1 的部分表格提前跨页合并，83 个表格块正文为空；UOCR2 缺 57 页；"
            "Logics 存在重复输出且未保存图像坐标。各榜保留覆盖范围，不能把这些结果当作完全等条件的模型能力结论。",
            "",
            "此次核对了 66 份来源报告：主榜 30 份（15 个配置各运行两个原生评测器），"
            "历史 36 份（81 篇 legacy 30 份＋129 篇 6 份）。"
            "同一页分数同时服务 Omni 与 AgentBuilder，不重复算作两次评分。所有来源哈希、分数和同数据同后端的 GT 一致；"
            "TEDS 使用过 upstream-apted 与已对账的精确加速求解器，具体来源保留在清单中。",
            "",
            "[来源清单](catalog.json) · [本次核对](verification.json) · "
            + link(path, PROJECT / "docs/metrics-comparison.md", "评分定义")
            + " · "
            + link(path, PROJECT / "docs/dataset-evaluation-design.md", "后续数据与图表方案"),
            "",
            "更新此入口：在项目根目录运行 `.venv/bin/python experiments/20261103/summarize_results.py`。"
            "只整理已完成报告，不调用模型、不重新评分。原始产物仍在 `artifacts/runs/`；旧重复汇总和跳转页已移除。",
        ],
    )
    return OUTPUT


if __name__ == "__main__":
    print(build_results() / "README.md")
    print(PUBLIC_REPORT)
