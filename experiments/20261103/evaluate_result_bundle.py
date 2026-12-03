"""Evaluate a results_only JSONL bundle with frozen GT and both preprocessing presets.

Usage: .venv/bin/python experiments/20261103/evaluate_result_bundle.py SOURCE OUTPUT --jobs 3
Resume an interrupted run with the same command. Completed reports are checked
against the prepared input hashes; nonempty incomplete reports are preserved.
"""

import argparse
import csv
import json
import shutil
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path

from doc_parse_bench.backends.runner import evaluate
from doc_parse_bench.benchmark import _write_summary, collect_reports
from doc_parse_bench.compatibility import prepare_legacy
from doc_parse_bench.compatibility.cleaning import CleaningOptions, normalize_markdown
from doc_parse_bench.exporters import export_predictions
from doc_parse_bench.io import read_json, safe_name, sha256, write_json
from doc_parse_bench.metrics import normalize_report_metrics
from doc_parse_bench.predictions import import_predictions
from doc_parse_bench.profiles import resolve_options
from doc_parse_bench.provenance import conversion_provenance

ROOT = Path(__file__).resolve().parents[2]
ADAPTERS = {
    "mineru4_standard": "MinerU-4.x",
    "mineru4_advanced": "MinerU-4.x",
    "mineru31": "MinerU-3.x",
    "oxr": "Markdown",
    "logics_single": "Markdown",
    "logics_3page": "Markdown",
}
MODEL_LABELS = {
    "MinerU": "MinerU（此前基线）",
    "mineru31": "MinerU 3.1（20261103 结果包）",
    "mineru4_standard": "MinerU 4.x 标准版（20261103 结果包）",
    "mineru4_advanced": "MinerU 4.x 高级版（20261103 结果包）",
    "logics_single": "Logics 单页",
    "logics_3page": "Logics 三页",
    "oxr": "OXR",
}
PREVIOUS_MODELS = ("NaviDC-OCR", "OvisOCR2", "Unlimited-OCR-2")
for _model in ("mineru31", "mineru4_standard", "mineru4_advanced"):
    for _treatment, _suffix in (("rules", "＋纯规则"), ("vlm", "＋规则＋DeepSeek Flash")):
        MODEL_LABELS[f"{_model}+{_treatment}"] = MODEL_LABELS[_model] + _suffix


def refresh_summary_labels(directory):
    """Add readable model identities while retaining raw IDs and all scores."""
    rows = read_json(directory / "summary.json")
    rows = [
        {
            **normalize_report_metrics(row, row["backend"]),
            "model_display_name": MODEL_LABELS.get(row["model"], row["model"]),
        }
        for row in rows
    ]
    _write_summary(rows, directory)


def integrate_reports(output):
    """Combine completed reports; the old MinerU baseline is excluded from tables."""
    selections = []
    for dataset in ("81", "129"):
        selections.extend(
            (dataset, p.parent)
            for p in sorted((output / "results" / dataset).glob("*/*/*/metrics.json"))
        )
    for profile in ("standard", "legacy-preprocessing"):
        for model in PREVIOUS_MODELS:
            for backend in ("OmniDocBench", "MPDocBench"):
                selections.append(
                    ("81", ROOT / "artifacts/runs" / profile / "results" / model / backend)
                )
    composition = ROOT / "artifacts/runs/compose-20261103"
    composition_reports = []
    if (composition / "evaluation-status.json").exists():
        status = read_json(composition / "evaluation-status.json")
        if status["status"] == "complete":
            composition_reports = [
                p.parent for p in sorted((composition / "results").glob("*/*/*/metrics.json"))
            ]
            if len(composition_reports) != 24:
                raise ValueError("Expected 12 composition experiments with two evaluators each")
            selections.extend(("81", p) for p in composition_reports)
    groups = {"81": [], "129": []}
    seen, sources = set(), []
    for dataset, report in selections:
        provenance = read_json(report / "provenance.json")
        model, backend = report.parent.name, provenance["backend"]
        profile = provenance["preprocessing"]["profile"]
        key = (dataset, model, backend, profile)
        if model == "MinerU" or key in seen:
            raise ValueError(f"Excluded or duplicate model in integrated report: {key}")
        if dataset == "129" and not model.startswith("mineru"):
            raise ValueError(f"Historical dataset only includes MinerU: {key}")
        seen.add(key)
        if dataset == "81":
            gt = output / "gt81" / backend / "gt.json"
            if provenance["gt_sha256"] != sha256(gt):
                raise ValueError(f"Different ground truth: {report}")
        groups[dataset].append(
            {
                "model": model,
                "model_display_name": MODEL_LABELS.get(model, model),
                "backend": backend,
                "preprocessing_profile": profile,
                "expected": provenance["expected"],
                "provided": provenance["provided"],
                **normalize_report_metrics(read_json(report / "metrics.json"), backend),
            }
        )
        sources.append(
            {
                "dataset": dataset,
                "model": model,
                "backend": backend,
                "profile": profile,
                "report": str(report.resolve()),
                "metrics_sha256": sha256(report / "metrics.json"),
                "provenance_sha256": sha256(report / "provenance.json"),
                "gt_sha256": provenance["gt_sha256"],
                "teds_solver": provenance.get("teds_solver"),
            }
        )
    if len(groups["81"]) != 36 + len(composition_reports) or len(groups["129"]) != 6:
        raise ValueError("Unexpected number of selected evaluation reports")
    combined = output / "combined"
    for dataset, rows in groups.items():
        directory = combined / dataset
        directory.mkdir(parents=True, exist_ok=True)
        _write_summary(rows, directory)
    # Keep the previously shared link current, using the same selected models.
    directory = output / "with-previous-81"
    directory.mkdir(exist_ok=True)
    _write_summary(groups["81"], directory)
    rows = [
        {"dataset_documents": int(dataset), **r} for dataset, group in groups.items() for r in group
    ]
    write_json(combined / "all-scores.json", rows)
    with (combined / "all-scores.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)
    write_json(
        combined / "sources.json",
        {
            "excluded_from_summary": ["MinerU"],
            "previous_models_included": PREVIOUS_MODELS,
            "dataset_81": {
                "models": len({row["model"] for row in groups["81"]}),
                "experiments": len(groups["81"]) // 2,
                "evaluators_per_experiment": ["OmniDocBench", "MPDocBench"],
                "evaluations": len(groups["81"]),
            },
            "dataset_129": {"models": 3, "evaluations": 6, "scope": "MinerU only"},
            "composition": {
                "included": bool(composition_reports),
                "experiments": len(composition_reports) // 2,
                "reports": len(composition_reports),
                "source": str(composition),
            },
            "ocr_or_metrics_rerun": False,
            "sources": sources,
        },
    )
    write_json(
        combined / "verification.json",
        {
            "status": "complete",
            "dataset81_models": len({row["model"] for row in groups["81"]}),
            "dataset81_experiments": len(groups["81"]) // 2,
            "dataset81_evaluations": len(groups["81"]),
            "dataset129_models": 3,
            "dataset129_evaluations": 6,
            "dataset129_mineru_only": True,
            "previous_models_included": list(PREVIOUS_MODELS),
            "composition_reports_included": len(composition_reports),
            "old_mineru_excluded_from_summary": True,
            "native_scores_match_sources": True,
            "derived_report_metrics_normalized": True,
            "agentbuilder_rows": sum(r.get("agentbuilder_overall") is not None for r in rows),
            "agentbuilder_only_from_omnidocbench": all(
                (r.get("agentbuilder_overall") is not None) == (r["backend"] == "OmniDocBench")
                for r in rows
            ),
            "all_rows_have_title": all(r.get("title") is not None for r in rows),
            "historical_weighted_rows": sum(
                r.get("historical_weighted_overall") is not None for r in rows
            ),
            "evaluation_reruns_for_integration": 0,
        },
    )


def markdown_hashes(path):
    return {p.name: sha256(p) for p in sorted(path.glob("*.md"))}


def comparison_sections(rows, dataset):
    """Keep the three leaderboards independent, with history outside the rankings."""
    lines = [
        f"## {dataset} 篇数据集" if dataset == "81" else "## 129 篇历史兼容核对（不入正式榜）",
        "",
    ]

    def score(value):
        return "—" if value is None else f"{value:.4f}"

    def pairs(group):
        return {
            model: {r["preprocessing_profile"]: r for r in group if r["model"] == model}
            for model in sorted({r["model"] for r in group})
        }

    def metric_table(group, metrics):
        lines.extend(
            [
                "| 模型 | 指标 | legacy 关 | legacy 开 | 差值（开−关） |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for model, pair in pairs(group).items():
            for metric in metrics:
                a, b = pair["standard"].get(metric), pair["legacy"].get(metric)
                delta = "—" if a is None or b is None else f"{b - a:+.4f}"
                lines.append(
                    f"| {MODEL_LABELS.get(model, model)} | {metric} | {score(a)} | {score(b)} | {delta} |"
                )
        lines.append("")

    if dataset == "129":
        lines.extend(
            [
                "这些结果仅用于历史兼容核对，不进入 AgentBuilder、OmniDocBench 或 MPDocBench 三个正式榜。",
                "historical_weighted_overall 保留此前的历史加权值；它不是当前 AgentBuilder 分数。",
                "",
            ]
        )
        metric_table(
            rows,
            [
                "historical_weighted_overall",
                "text_accuracy",
                "table_accuracy",
                "table_teds",
                "table_teds_s",
                "reading_order_accuracy",
                "formula_accuracy",
                "title",
                "legacy_stage_overall",
            ],
        )
        lines.append("[历史兼容完整分项](combined/129/summary.md)\n")
        return lines

    omni = [r for r in rows if r["backend"] == "OmniDocBench"]
    mp = [r for r in rows if r["backend"] == "MPDocBench"]
    lines.extend(
        [
            "### AgentBuilder 榜",
            "",
            "仅使用 OmniDocBench 按页分项和自定义 title：文本准确率／TEDS／顺序准确率／title 权重为 0.3／0.3／0.3／0.1。",
            "[独立榜单](combined/81/leaderboards/AgentBuilder/summary.md)",
            "",
        ]
    )
    metric_table(omni, ["agentbuilder_overall"])
    lines.extend(
        [
            "AgentBuilder 分项：",
            "",
            "| 模型 | 前处理 | 文本准确率 | TEDS | 顺序准确率 | title | AgentBuilder 总分 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in omni:
        values = [MODEL_LABELS.get(row["model"], row["model"]), row["preprocessing_profile"]]
        values.extend(
            score(row.get(k))
            for k in (
                "text_accuracy",
                "table_teds",
                "reading_order_accuracy",
                "title",
                "agentbuilder_overall",
            )
        )
        lines.append("| " + " | ".join(values) + " |")
    lines.extend(
        [
            "",
            "### OmniDocBench 榜",
            "",
            "原生按页指标；FormulaCDM 未计算时，官方 Overall 留空。",
            "[独立榜单](combined/81/leaderboards/OmniDocBench/summary.md)",
            "",
        ]
    )
    metric_table(
        omni,
        [
            "text_edit",
            "formula_edit",
            "formula_cdm",
            "table_teds",
            "table_teds_s",
            "reading_order_edit",
            "omnidocbench_overall",
        ],
    )
    lines.extend(
        [
            "### MPDocBench 榜",
            "",
            "原生按文档指标，分别展示跨页合并、标题树、图像及关联分项；不计算或展示 AgentBuilder 总分。",
            "[独立榜单](combined/81/leaderboards/MPDocBench/summary.md)",
            "",
        ]
    )
    metric_table(
        mp,
        [
            "text_edit",
            "merged_text_edit",
            "formula_edit",
            "formula_cdm",
            "table_teds",
            "table_teds_s",
            "merged_table_teds",
            "reading_order_edit",
            "head_teds",
            "figure_f1",
            "text_relation_f1",
            "table_relation_f1",
        ],
    )
    lines.extend(["edit 越低越好，TEDS、HeadTEDS 和 F1 越高越好。三个榜分别解读。", ""])
    return lines


def prepare(source, output):
    """Split only the saved predictions; keep the original bundle intact."""
    identity = {p.name: sha256(p) for p in sorted(source.glob("*.jsonl"))}
    if (output / "preparation.json").exists():
        previous = read_json(output / "preparation.json")
        if previous["source_sha256"] != identity:
            raise ValueError("Bundle changed since preparation")
        return previous
    rows81 = [json.loads(line) for line in (source / "results_81.jsonl").open() if line.strip()]
    rows129 = [json.loads(line) for line in (source / "results_129.jsonl").open() if line.strip()]
    baseline = ROOT / "artifacts/runs/standard/prepared"
    gt81 = {p.stem for p in (baseline / "gt_ir/documents").glob("*.json")}
    gt129 = {p.stem for p in (ROOT / "data/legacy/groundtruth").glob("*.md")}
    if len(gt81) != 81 or len(gt129) != 129:
        raise ValueError("Expected frozen 81/129 document datasets")
    audit = {
        "source": str(source),
        "source_sha256": identity,
        "ocr_inference_performed": False,
        "models": {},
        "preprocessing_effects": [],
        "inference_configuration": "not_included_in_bundle; model_labels_only",
        "conversion": conversion_provenance(),
        "options": {
            profile: asdict(resolve_options(profile)) for profile in ("standard", "legacy")
        },
    }
    shutil.copytree(baseline / "gt", output / "gt81")
    audit["gt81_sha256"] = {
        backend: sha256(output / "gt81" / backend / "gt.json")
        for backend in ("OmniDocBench", "MPDocBench")
    }
    audit["gt129_sha256"] = markdown_hashes(ROOT / "data/legacy/groundtruth")
    for dataset, rows, expected in (("81", rows81, gt81), ("129", rows129, gt129)):
        for model in sorted({r["model"] for r in rows}):
            safe_name(model)
            subset = [r for r in rows if r["model"] == model]
            if len(subset) != len(expected) or {r["stem"] for r in subset} != expected:
                raise ValueError(f"Incomplete or duplicate document set: {dataset}/{model}")
            split = output / "sources" / dataset / model
            split.mkdir(parents=True)
            for row in subset:
                stem = safe_name(row["stem"])
                if dataset == "129":
                    (split / f"{stem}.md").write_text(row["markdown"], encoding="utf-8")
                elif row["format"] == "content_list":
                    write_json(split / f"{stem}.json", row["content"])
                elif row["format"] == "pages":
                    write_json(split / f"{stem}.json", row)
                else:
                    raise ValueError(row["format"])
            if dataset == "81":
                ir = output / "ir81" / model
                imported = import_predictions(split, ir, ADAPTERS[model])
                audit["models"][f"81/{model}"] = {
                    "documents": imported["documents"],
                    "pages": imported["pages"],
                    "adapter": ADAPTERS[model],
                    "issues": imported["issues"],
                }
                native = output / "native81" / model
                export_predictions(ir / "documents", native)
                for profile in ("standard", "legacy"):
                    dest = output / "prepared" / dataset / profile / model
                    shutil.copytree(native, dest)
                    options = resolve_options(profile)
                    cleaning = CleaningOptions(
                        options.replace_embedded_images, options.expand_chart_details
                    )
                    for md in dest.glob("*/*.md"):
                        md.write_text(
                            normalize_markdown(md.read_text(encoding="utf-8"), cleaning),
                            encoding="utf-8",
                        )
            else:
                audit["models"][f"129/{model}"] = {"documents": len(subset)}
                for profile in ("standard", "legacy"):
                    options = resolve_options(profile)
                    prepare_legacy(
                        split,
                        output / "prepared" / dataset / profile / model,
                        CleaningOptions(
                            options.replace_embedded_images, options.expand_chart_details
                        ),
                    )
            for backend in (
                ("OmniDocBench", "MPDocBench") if dataset == "81" else ("legacy_compat",)
            ):
                base = output / "prepared" / dataset
                suffix = Path(backend) if dataset == "81" else Path()
                a, b = (
                    markdown_hashes(base / profile / model / suffix)
                    for profile in ("standard", "legacy")
                )
                audit["preprocessing_effects"].append(
                    {
                        "dataset": dataset,
                        "model": model,
                        "backend": backend,
                        "changed_inputs": [
                            name
                            for name in sorted(a.keys() | b.keys())
                            if a.get(name) != b.get(name)
                        ],
                    }
                )
    write_json(output / "preparation.json", audit)
    return audit


def evaluate_group(task, source, output):
    dataset, model, backend, profiles = task
    gt = (
        (output / "gt81" / backend / "gt.json")
        if dataset == "81"
        else ROOT / "data/legacy/groundtruth"
    )
    title_gt = output / "gt81" / backend / "markdown" if dataset == "81" else gt
    reports = []
    for profile in profiles:
        pred = output / "prepared" / dataset / profile / model
        if dataset == "81":
            pred /= backend
        report = output / "results" / dataset / profile / model / backend
        options = resolve_options(profile)
        settings = {
            "allow_missing": options.allow_missing,
            "cdm": options.formula_cdm,
            "figure": options.figure_metric and backend == "MPDocBench",
            "relations": options.relation_metrics and backend == "MPDocBench",
            "exact_teds": options.exact_teds,
        }
        if model.startswith("logics") and backend == "OmniDocBench":
            settings["cache_latex_success"] = True
        preprocessing = {
            "profile": profile,
            "replace_embedded_images": options.replace_embedded_images,
            "expand_chart_details": options.expand_chart_details,
        }
        inputs = {
            "predictions": markdown_hashes(pred),
            "title_gt": markdown_hashes(title_gt),
            "gt": sha256(gt) if gt.is_file() else markdown_hashes(gt),
            "backend": backend,
            "settings": settings,
        }
        if (report / "provenance.json").exists() and (report / "metrics.json").exists():
            provenance = read_json(report / "provenance.json")
            if provenance.get("bundle_evaluation", {}).get("inputs") != inputs:
                raise ValueError(f"Completed report inputs differ: {report}")
        elif reports:
            previous = reports[0]
            origin = read_json(previous / "provenance.json")
            if origin["bundle_evaluation"]["inputs"] != inputs:
                raise ValueError("Reuse attempted with different inputs")
            shutil.copytree(previous, report)
            write_json(report / "original_provenance.json", origin)
            origin.update(
                {
                    "preprocessing": preprocessing,
                    "score_reuse": {
                        "source_report": str(previous),
                        "identical_inputs": True,
                        "source_metrics_sha256": sha256(previous / "metrics.json"),
                        "source_provenance_sha256": sha256(previous / "provenance.json"),
                    },
                }
            )
            write_json(report / "provenance.json", origin)
            with (report / "report.md").open("a", encoding="utf-8") as stream:
                stream.write(
                    f"\n前处理预设：{profile}；与 {previous} 输入哈希完全相同，复用该次指标。\n"
                )
        else:
            if report.exists():
                report.rename(report.with_name(backend + f".incomplete-{time.time_ns()}"))
            print(f"START {dataset}/{profile}/{model}/{backend}", flush=True)
            started = time.time()
            evaluate(backend, gt, pred, report, title_gt, preprocessing=preprocessing, **settings)
            provenance = read_json(report / "provenance.json")
            provenance["bundle_evaluation"] = {
                "source": str(source),
                "dataset": dataset,
                "model": model,
                "inputs": inputs,
                "elapsed_seconds": round(time.time() - started, 2),
            }
            write_json(report / "provenance.json", provenance)
        reports.append(report)
        print(f"DONE {dataset}/{profile}/{model}/{backend}", flush=True)
    return [str(p) for p in reports]


def write_comparison(output, audit):
    integrate_reports(output)
    repeated = {}
    formula_heavy_pages = []
    empty_mineru31_tables = []
    source = Path(audit["source"]) / "results_81.jsonl"
    for line in source.open(encoding="utf-8"):
        row = json.loads(line)
        model = row["model"]
        if model == "mineru31":
            for index, block in enumerate(row["content"]):
                if block["type"] == "table" and not (
                    block.get("table_body") or block.get("content") or block.get("text")
                ):
                    empty_mineru31_tables.append(
                        {
                            "document": row["stem"],
                            "page": block["page_idx"] + 1,
                            "source_block_index": index,
                        }
                    )
        if not model.startswith("logics"):
            continue
        repeated.setdefault(model, [])
        for page in row["pages"]:
            content = "\n\n".join(str(b.get("content", "")) for b in page["blocks"])
            if content.count("$") >= 1000:
                formula_heavy_pages.append(
                    {
                        "model": model,
                        "document": row["stem"],
                        "page": page["page"],
                        "characters": len(content),
                        "dollar_markers": content.count("$"),
                        "longest_block_characters": max(
                            (len(str(b.get("content", ""))) for b in page["blocks"]), default=0
                        ),
                    }
                )
            counts = Counter(
                (b["type"], b.get("content", "")) for b in page["blocks"] if b.get("content")
            )
            if not counts:
                continue
            (kind, content), count = counts.most_common(1)[0]
            if count >= 20:
                repeated[model].append(
                    {
                        "document": row["stem"],
                        "page": page["page"],
                        "type": kind,
                        "count": count,
                        "content_prefix": content[:300],
                    }
                )
    write_json(
        output / "logics-repetition-audit.json",
        {
            "criterion": "same nonempty type/content block repeated >=20 times on one page",
            "source_sha256": sha256(source),
            "findings": repeated,
            "formula_heavy_pages": formula_heavy_pages,
            "predictions_modified": False,
        },
    )
    write_json(
        output / "input-limitations.json",
        {
            "mineru31_empty_table_bodies": empty_mineru31_tables,
            "empty_table_documents": len({r["document"] for r in empty_mineru31_tables}),
            "source_sha256": sha256(source),
            "predictions_modified": False,
            "note": "Some cross-page table bodies are already merged onto the first page in the source content_list; original per-page table bodies cannot be recovered from this bundle.",
        },
    )
    lines = [
        "# 2026-11-03 模型评测汇总",
        "",
        "81 篇新集与 129 篇历史集分别评测，不能跨数据集或后端横比。",
        "分数来自本地冻结 GT 与当前评测器，不是包内附带的官方榜单成绩。",
        "81 篇总表包含六个原始模型／推理配置，以及此前 NaviDC-OCR、OvisOCR2、Unlimited-OCR-2；新 MinerU 的组合处理完成后，也整合纯规则和规则＋DeepSeek Flash 两类派生配置。此前名为 MinerU 的旧基线已从汇总表移除，原始结果保留。",
        "新 MinerU 3.x 原始标签为 mineru31，单独列为“MinerU 3.1（20261103 结果包）”。129 篇仅保留新 MinerU 3.1、4.x 标准版、4.x 高级版三项，各有 standard（legacy 关）和 legacy（legacy 开）结果。其他模型只展示 81 篇结果。",
        "legacy 只启用 base64 图片替换及图表 details 展开；不会重新开启推理时的 chart_analysis。",
        "三个正式榜独立展示：AgentBuilder 使用 OmniDocBench 按页分项加 title；OmniDocBench、MPDocBench 各展示其原生指标。MPDocBench 不套用 AgentBuilder 公式，129 篇历史兼容结果另列，不进入三个正式榜。",
        "FormulaCDM 未计算，OmniDocBench 官方 Overall 留空。",
        "完整分数下载：[CSV](combined/all-scores.csv) · [JSON](combined/all-scores.json)；汇总来源见 [sources.json](combined/sources.json)。",
        "",
    ]
    composition_source = read_json(output / "combined/sources.json")["composition"]
    if composition_source["included"]:
        lines.extend(
            [
                "新增 12 组结构组合实验，每组同时运行 OmniDocBench 和 MPDocBench，共 24 份新评分报告；81 篇现含 15 个原始／派生配置 × 两种前处理，即 30 组实验、60 份评分报告，另保留 129 篇的 6 份历史兼容报告。",
                "原始／纯规则／规则＋VLM 的增量对照：[组合处理对照](../compose-20261103/comparison.md)。图文结构处理已通过来源审计，未读取 GT；两种前处理都在组合后应用。",
                "",
            ]
        )
    for dataset in ("81", "129"):
        refresh_summary_labels(output / "summary" / dataset)
        rows = [
            normalize_report_metrics(row, row["backend"])
            for row in read_json(output / "combined" / dataset / "summary.json")
        ]
        lines.extend(comparison_sections(rows, dataset))
    lines.extend(
        [
            "## 输入核对",
            "",
            "| 数据集 | 模型 | 后端 | legacy 改变的页／文档数 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for item in audit["preprocessing_effects"]:
        lines.append(
            f"| {item['dataset']} | {item['model']} | {item['backend']} | {len(item['changed_inputs'])} |"
        )
    lines.extend(
        [
            "",
            "MinerU 3.1 的 81 篇 content_list 只有 594 页：rd_10e323710bd3 第 6 页、rd_a557c134 第 13 页、rd_fab8a9c4 第 6 页没有保存块，按空预测计分；核对这三页的 GT 也均为空白。",
            f"MinerU 3.1 另有 {len(empty_mineru31_tables)} 个表格块的原始正文为空，涉及 {len({r['document'] for r in empty_mineru31_tables})} 篇文档。抽查 rd_070bdec8e2f3 等发现跨页表格已集中在首张表中，后续页留下空块；原始分页结构无法由此恢复。按页 OmniDocBench 的表格分受这一输入表示限制，不能直接当作与其他未合并输出完全相同的逐页识别能力比较。详见 input-limitations.json。",
            f"Logics 单页输出有 {len(repeated.get('logics_single', []))} 页出现同一块重复至少 20 次，三页输出有 {len(repeated.get('logics_3page', []))} 页；原样计分，未截断或删除。证据见 logics-repetition-audit.json。",
            "本包 Logics 两种输出均未保存 image 块、bbox 或显式跨页关联字段。本次只按保存的 blocks 计分，不从图注或 GT 补造这些信息；FigureF1 等结构分必须结合该输入限制解读。",
            "此前 Unlimited-OCR-2 的 81 篇结果只有 540/597 页，缺失 57 页沿用原评测的空预测策略；此次仅整合已有分数，未重新推理或重跑评测。各次评测的求解器配置和来源保留在原 provenance.json，并列于 combined/sources.json。",
            "Logics 还存在块内部公式大量重复的页面，另列于 logics-repetition-audit.json 的 formula_heavy_pages；因此“无重复块”不代表无块内重复。OmniDocBench 仅缓存相同公式的成功归一化结果以加速，失败／超时仍按原逻辑处理；不删除输出内容。等价验证见 artifacts/smoke/latex-success-cache/verification.json。",
            "包内不含推理配置：单页／三页、standard／advanced 均为原输出标签，无法由此确认服务参数或 chart_analysis 开关。",
            "129 篇直接使用服务最终 Markdown；81 篇使用结构化输出，额外保留嵌套图注、表注、代码和显式 continues_prev 关系。",
            "81 篇中 MinerU 的视觉内容按 image + details 格式恢复后才应用预设；旧版 MinerU 适配器与原生评测器代码未修改。",
            "每项 provenance.json 记录输入哈希、评测开关；相同输入复用记录在 score_reuse 中。",
            "",
        ]
    )
    (output / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    deltas, unchanged_input_differences = [], []
    for item in audit["preprocessing_effects"]:
        if not item["model"].startswith("mineru"):
            continue
        base = output / "results" / item["dataset"]
        scores = {
            profile: read_json(
                base / profile / item["model"] / item["backend"] / "per_doc_scores.json"
            )
            for profile in ("standard", "legacy")
        }
        for unit in sorted(scores["standard"].keys() | scores["legacy"].keys()):
            a, b = (
                normalize_report_metrics(scores[profile].get(unit, {}), item["backend"])
                for profile in ("standard", "legacy")
            )
            values = {
                "dataset": item["dataset"],
                "model": item["model"],
                "backend": item["backend"],
                "unit": unit,
            }
            for metric in sorted(a.keys() | b.keys()):
                values[metric + "_standard"] = a.get(metric)
                values[metric + "_legacy"] = b.get(metric)
                if a.get(metric) is not None and b.get(metric) is not None:
                    values[metric + "_delta"] = b[metric] - a[metric]
            if unit not in {Path(name).stem for name in item["changed_inputs"]}:
                changed_metrics = {
                    metric: values[metric + "_delta"]
                    for metric in a.keys() | b.keys()
                    if abs(values.get(metric + "_delta", 0)) > 1e-10
                }
                if changed_metrics:
                    unchanged_input_differences.append(
                        {
                            "dataset": item["dataset"],
                            "model": item["model"],
                            "backend": item["backend"],
                            "unit": unit,
                            "metric_deltas": changed_metrics,
                        }
                    )
            deltas.append(values)
    with (output / "mineru-legacy-per-unit-deltas.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, list(dict.fromkeys(k for r in deltas for k in r)))
        writer.writeheader()
        writer.writerows(deltas)
    reports = [
        output / "results" / item["dataset"] / profile / item["model"] / item["backend"]
        for item in audit["preprocessing_effects"]
        for profile in ("standard", "legacy")
    ]
    verification = {
        "expected_reports": len(reports),
        "completed_reports": sum((p / "metrics.json").exists() for p in reports),
        "reused_identical_inputs": sum(
            "score_reuse" in read_json(p / "provenance.json") for p in reports
        ),
        "source_bundle_unchanged": all(
            sha256(Path(audit["source"]) / name) == digest
            for name, digest in audit["source_sha256"].items()
        ),
        "unchanged_input_score_differences": unchanged_input_differences,
    }
    write_json(output / "verification.json", verification)
    if unchanged_input_differences:
        with (output / "comparison.md").open("a", encoding="utf-8") as stream:
            stream.write(
                f"\n注意：有 {len(unchanged_input_differences)} 个输入未变化的单位出现分项变化，详见 verification.json；这些差异不能归因于 legacy 前处理。\n"
            )
    for directory in ("with-previous-81", "mineru81-summary", "mineru129-summary", "progress"):
        if (output / directory / "summary.json").exists():
            refresh_summary_labels(output / directory)
    # Keep the complete local batch's public entry compact after regenerating evidence.
    if (
        output.resolve() == ROOT / "artifacts/runs/results-only-20261103"
        and len(read_json(output / "combined/sources.json")["sources"]) == 66
    ):
        from summarize_results import build_results

        return build_results() / "README.md"
    return output / "comparison.md"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument(
        "--report-only", action="store_true", help="仅重生成派生报告，不重跑评测或推理"
    )
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if args.report_only:
        report = write_comparison(output, read_json(output / "preparation.json"))
        print(f"REPORTS UPDATED: {report}")
        return
    audit = prepare(source, output)
    tasks = []
    for item in audit["preprocessing_effects"]:
        profiles = (
            [["standard"], ["legacy"]] if item["changed_inputs"] else [["standard", "legacy"]]
        )
        for group in profiles:
            tasks.append((item["dataset"], item["model"], item["backend"], group))
    # Prioritize requested MinerU comparisons on the 81-document dataset.
    tasks.sort(key=lambda t: (t[0] != "81", not t[1].startswith("mineru"), t[1], t[2], t[3]))
    status = {"status": "running", "task_groups": len(tasks), "completed": [], "failures": []}
    write_json(output / "status.json", status)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(evaluate_group, task, source, output): task for task in tasks}
        for future in as_completed(futures):
            task = futures[future]
            try:
                status["completed"].extend(future.result())
            except Exception as error:
                status["failures"].append({"task": task, "error": str(error)})
                print(f"FAILED {task}: {error}", flush=True)
            write_json(output / "status.json", status)
    if status["failures"]:
        status["status"] = "failed"
        write_json(output / "status.json", status)
        raise RuntimeError("See status.json for failed evaluations")
    for dataset in ("81", "129"):
        summary = output / "summary" / dataset
        if not summary.exists():
            collect_reports([output / "results" / dataset], summary)
    report = write_comparison(output, audit)
    status["status"] = "complete"
    write_json(output / "status.json", status)
    print(f"COMPLETE: {report}", flush=True)


if __name__ == "__main__":
    main()
