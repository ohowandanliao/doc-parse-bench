"""Compare new MinerU outputs with composition rules and DeepSeek Flash.

Each experiment is model × composition × preprocessing and runs both evaluators.
Credentials are read only inside this process; request headers are never saved.
"""

import argparse
import csv
import importlib.util
import os
import re
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

from doc_parse_bench.backends.runner import evaluate
from doc_parse_bench.benchmark import _write_summary
from doc_parse_bench.compatibility.cleaning import CleaningOptions, normalize_markdown
from doc_parse_bench.compose_bridge import composition_input, render_composition
from doc_parse_bench.io import read_json, sha256, write_json
from doc_parse_bench.metrics import normalize_report_metrics
from doc_parse_bench.schema import Document

PROJECT = Path(__file__).resolve().parents[2]
BASE = PROJECT / "artifacts/runs/results-only-20261103"
MODELS = ("mineru31", "mineru4_standard", "mineru4_advanced")
TREATMENTS = ("rules", "vlm")
BACKENDS = ("OmniDocBench", "MPDocBench")


def load_composer(root):
    snapshot = root / "composer-source"
    if not snapshot.exists():
        source = Path("/Users/yixuan/Documents/mineru-vlm-compose")
        snapshot.mkdir()
        shutil.copytree(
            source / "src", snapshot / "src", ignore=shutil.ignore_patterns("__pycache__")
        )
        shutil.copytree(source / "configs", snapshot / "configs")
        shutil.copyfile(source / "UPSTREAM.json", snapshot / "UPSTREAM.json")
        write_json(
            snapshot / "identity.json",
            {
                "source": str(source),
                "source_sha256": {
                    str(p.relative_to(snapshot)): sha256(p) for p in sorted(snapshot.rglob("*.py"))
                },
                "export_addition": "Save rules_ir.json and rules_audit.json before VLM; processing unchanged.",
            },
        )
    sys.path.insert(0, str(snapshot / "src"))
    from mineru_vlm_compose.config import load_config
    from mineru_vlm_compose.core.tables import render_table
    from mineru_vlm_compose.pipeline import compose

    config = load_config(snapshot / "configs/deepseek-flash.toml")
    assert config.model.model == "deepseek-flash" and config.model.vision
    return compose, config, render_table


def load_credentials():
    if os.environ.get("DEEPSEEK_API_KEY"):
        return
    path = Path("/Users/yixuan/Documents/deepseek_api_key.md")
    matches = re.findall(r"\bsk-[A-Za-z0-9_-]+\b", path.read_text(encoding="utf-8"))
    if len(matches) != 1:
        raise ValueError("Expected one DeepSeek key in the local credential file")
    os.environ["DEEPSEEK_API_KEY"] = matches[0]


def prepare_document(root, model, stem, compose, config, render_table):
    source = BASE / "ir81" / model / "documents" / (stem + ".json")
    dest = root / "composed" / model / stem
    pdf = PROJECT / "data/annotations/sources" / (stem + ".pdf")
    digest, pdf_digest = sha256(source), sha256(pdf)
    complete = dest / "benchmark-export.json"
    if complete.exists():
        previous = read_json(complete)
        if previous["source_sha256"] != digest or previous["pdf_sha256"] != pdf_digest:
            raise ValueError(f"Composition input changed: {model}/{stem}")
        return previous
    if (dest / "stats.json").exists():
        stats = read_json(dest / "stats.json")
    else:
        if dest.exists():
            dest.rename(dest.with_name(stem + f".incomplete-{time.time_ns()}"))
        prepared = root / "inputs" / model / (stem + ".json")
        write_json(prepared, composition_input(Document.load(source)))
        result = compose(prepared, dest, config=config, pdf=pdf, cache_dir=root / "model-cache")
        stats = result.statistics
    if stats["status"] not in {"ok", "no_candidates"}:
        # Never publish a failed VLM request's rule fallback as a successful VLM.
        raise RuntimeError(
            f"Composition degraded for {model}/{stem}: {stats.get('error', stats['status'])}"
        )
    assert stats["audit"]["source_coverage"]
    assert read_json(dest / "rules_audit.json")["source_coverage"]
    export_audits = {}
    for treatment, filename in (("rules", "rules_ir.json"), ("vlm", "document_ir.json")):
        ir = read_json(dest / filename)
        pages, document, projection = render_composition(ir, render_table)
        export_audits[treatment] = projection
        for profile in ("standard", "legacy"):
            cleaning = CleaningOptions(profile == "legacy", profile == "legacy")
            predictions = root / "prepared" / profile / f"{model}+{treatment}"
            for number, text in pages.items():
                path = predictions / "OmniDocBench" / f"{stem}__p{number:04d}.md"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(normalize_markdown(text, cleaning), encoding="utf-8")
            path = predictions / "MPDocBench" / (stem + ".md")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(normalize_markdown(document, cleaning), encoding="utf-8")
    record = {
        "model": model,
        "document": stem,
        "source": str(source),
        "source_sha256": digest,
        "pdf_sha256": pdf_digest,
        "status": stats["status"],
        "model_calls": stats["model_calls"],
        "receipt": stats["model"],
        "audit": stats["audit"],
        "rules_audit": read_json(dest / "rules_audit.json"),
        "exports": export_audits,
        "preprocessing_after_composition": True,
        "ground_truth_used_for_composition": False,
    }
    write_json(complete, record)
    print(f"COMPOSED {model}/{stem}; calls={stats['model_calls']}", flush=True)
    return record


def compose_all(root, jobs, pilot):
    compose, config, render_table = load_composer(root)
    load_credentials()
    tasks = [
        (model, p.stem)
        for model in MODELS
        for p in sorted((BASE / "ir81" / model / "documents").glob("*.json"))
    ]
    if len(tasks) != 243:
        raise ValueError("Expected 3 × 81 prediction documents")
    if pilot:
        tasks = [("mineru4_advanced", "rd_427a8b79d0b7")]
    status = {"status": "running", "expected": len(tasks), "completed": [], "failures": []}
    status_path = root / ("pilot-status.json" if pilot else "composition-status.json")
    write_json(status_path, status)
    # PDFium renders in independent processes; its API is not thread safe.
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {
            pool.submit(prepare_document, root, *task, compose, config, render_table): task
            for task in tasks
        }
        for future in as_completed(futures):
            task = futures[future]
            try:
                record = future.result()
                status["completed"].append(
                    {"model": task[0], "document": task[1], "calls": record["model_calls"]}
                )
            except Exception as error:
                status["failures"].append(
                    {"model": task[0], "document": task[1], "error": str(error)}
                )
                print(f"FAILED composition {task}: {error}", flush=True)
            write_json(status_path, status)
    status["status"] = "failed" if status["failures"] else "complete"
    write_json(status_path, status)
    if status["failures"]:
        raise RuntimeError(
            "Composition failed; failed VLM fallbacks are excluded from scored results"
        )
    if not pilot:
        for profile in ("standard", "legacy"):
            for model in MODELS:
                for treatment in TREATMENTS:
                    write_json(
                        root / "prepared" / profile / f"{model}+{treatment}" / "manifest.json",
                        {
                            "kind": "prediction",
                            "chart_policy": "native",
                            "context_policy": "composition",
                            "base_model": model,
                            "treatment": treatment,
                            "documents": 81,
                            "model": config.model.model if treatment == "vlm" else None,
                            "uses_ground_truth": False,
                            "composition_source": str(root / "composer-source/identity.json"),
                        },
                    )
    return status


def evaluate_one(root, model, treatment, profile, backend):
    name = f"{model}+{treatment}"
    pred = root / "prepared" / profile / name / backend
    dest = root / "results" / profile / name / backend
    hashes = {p.name: sha256(p) for p in sorted(pred.glob("*.md"))}
    gt = BASE / "gt81" / backend / "gt.json"
    settings = {
        "cdm": False,
        "figure": backend == "MPDocBench",
        "relations": backend == "MPDocBench",
        "exact_teds": True,
        "cache_latex_success": backend == "OmniDocBench",
    }
    inputs = {"gt": sha256(gt), "predictions": hashes, "settings": settings}
    if (dest / "metrics.json").exists() and (dest / "provenance.json").exists():
        previous = read_json(dest / "provenance.json")
        if previous.get("composition_evaluation", {}).get("inputs") != inputs:
            raise ValueError(f"Completed evaluation inputs differ: {dest}")
        return
    if dest.exists():
        dest.rename(dest.with_name(backend + f".incomplete-{time.time_ns()}"))
    print(f"EVALUATING {name}/{profile}/{backend}", flush=True)
    evaluate(
        backend,
        gt,
        pred,
        dest,
        BASE / "gt81" / backend / "markdown",
        allow_missing=True,
        preprocessing={
            "profile": profile,
            "replace_embedded_images": profile == "legacy",
            "expand_chart_details": profile == "legacy",
        },
        **settings,
    )
    provenance = read_json(dest / "provenance.json")
    provenance["composition_evaluation"] = {
        "inputs": inputs,
        "base_model": model,
        "treatment": treatment,
        "structural_model": "deepseek-flash" if treatment == "vlm" else None,
        "composition_status": str(root / "composition-status.json"),
        "composer_source": read_json(root / "composer-source/identity.json"),
    }
    write_json(dest / "provenance.json", provenance)
    print(f"EVALUATED {name}/{profile}/{backend}", flush=True)


def evaluate_all(root, jobs):
    state = read_json(root / "composition-status.json")
    if state["status"] != "complete" or len(state["completed"]) != 243:
        raise ValueError("All 243 compositions must pass audit before batch scoring")
    tasks = [
        (m, t, p, b)
        for m in MODELS
        for t in TREATMENTS
        for p in ("standard", "legacy")
        for b in BACKENDS
    ]
    status = {
        "status": "running",
        "experiments": 12,
        "expected_reports": 24,
        "completed": [],
        "failures": [],
    }
    write_json(root / "evaluation-status.json", status)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(evaluate_one, root, *task): task for task in tasks}
        for future in as_completed(futures):
            task = futures[future]
            try:
                future.result()
                status["completed"].append(task)
            except Exception as error:
                status["failures"].append({"task": task, "error": str(error)})
                print(f"FAILED evaluation {task}: {error}", flush=True)
            write_json(root / "evaluation-status.json", status)
    status["status"] = "failed" if status["failures"] else "complete"
    write_json(root / "evaluation-status.json", status)
    if status["failures"]:
        raise RuntimeError("See evaluation-status.json")


def build_report(root):
    state = read_json(root / "evaluation-status.json")
    if state["status"] != "complete":
        raise ValueError("Evaluations are incomplete")
    spec = importlib.util.spec_from_file_location(
        "bundle", Path(__file__).with_name("evaluate_result_bundle.py")
    )
    bundle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bundle)
    rows = []
    for p in sorted((root / "results").glob("*/*/*/metrics.json")):
        prov = read_json(p.parent / "provenance.json")
        name = p.parent.parent.name
        base_model, treatment = name.split("+")
        label = bundle.MODEL_LABELS[base_model] + (
            "＋纯规则" if treatment == "rules" else "＋规则＋DeepSeek Flash"
        )
        rows.append(
            {
                "model": name,
                "model_display_name": label,
                "backend": prov["backend"],
                "preprocessing_profile": prov["preprocessing"]["profile"],
                "expected": prov["expected"],
                "provided": prov["provided"],
                **normalize_report_metrics(read_json(p), prov["backend"]),
            }
        )
    assert len(rows) == 24
    out = root / "summary"
    out.mkdir(exist_ok=True)
    _write_summary(rows, out)
    raw_rows = [
        normalize_report_metrics(r, r["backend"])
        for r in read_json(BASE / "combined/81/summary.json")
        if "+" not in r["model"]
    ]
    combined_rows = raw_rows + rows
    assert len(combined_rows) == 60 and "MinerU" not in {r["model"] for r in combined_rows}
    out = root / "combined-81"
    out.mkdir(exist_ok=True)
    _write_summary(combined_rows, out)
    lines = [
        "# 新 MinerU 3.1／4.x 叠加组合逻辑评测",
        "",
        "12 组新增实验，每组同时运行两个原生评测器，产出 24 份报告；结果分别进入 AgentBuilder、OmniDocBench、MPDocBench 三个独立榜。",
        "同一批 81 篇输入；纯规则和规则＋DeepSeek Flash 分别保存，legacy 在组合完成后应用。",
        "AgentBuilder 仅由 OmniDocBench 按页分项和 title 计算；MPDocBench 按文档的指标不套用 AgentBuilder 公式。",
        "原生匹配与计分不变；OmniDocBench 按来源页投影，MPDocBench 按组合后全文评分。",
        "[新增结果及三个独立榜](summary/summary.md) · [含此前模型的统一结果](combined-81/summary.md)",
        "完整分数下载：[CSV](all-scores.csv) · [JSON](all-scores.json)。129 篇历史兼容结果另列，不进入三个正式榜。",
        "",
    ]
    deltas = []

    def display(value):
        return "—" if value is None else f"{value:.4f}"

    boards = (
        ("AgentBuilder", "OmniDocBench", ("agentbuilder_overall",)),
        (
            "OmniDocBench",
            "OmniDocBench",
            (
                "text_edit",
                "formula_edit",
                "formula_cdm",
                "table_teds",
                "table_teds_s",
                "reading_order_edit",
                "omnidocbench_overall",
            ),
        ),
        (
            "MPDocBench",
            "MPDocBench",
            (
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
            ),
        ),
    )
    for board, backend, metrics in boards:
        lines.extend(
            [
                f"## {board} 榜",
                "",
                f"[独立榜单](combined-81/leaderboards/{board}/summary.md)",
                "",
                "| 模型 | legacy | 指标 | 原始 | 纯规则 | 规则＋VLM | 规则−原始 | VLM−规则 |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for model in MODELS:
            for profile in ("standard", "legacy"):
                baseline = normalize_report_metrics(
                    read_json(BASE / "results/81" / profile / model / backend / "metrics.json"),
                    backend,
                )
                pair = {
                    t: normalize_report_metrics(
                        read_json(
                            root / "results" / profile / f"{model}+{t}" / backend / "metrics.json"
                        ),
                        backend,
                    )
                    for t in TREATMENTS
                }
                for metric in metrics:
                    a, b, c = (
                        baseline.get(metric),
                        pair["rules"].get(metric),
                        pair["vlm"].get(metric),
                    )
                    rules_gain = None if a is None or b is None else b - a
                    vlm_gain = None if b is None or c is None else c - b
                    rule_delta = "—" if rules_gain is None else f"{rules_gain:+.4f}"
                    vlm_delta = "—" if vlm_gain is None else f"{vlm_gain:+.4f}"
                    lines.append(
                        f"| {bundle.MODEL_LABELS[model]} | {'开' if profile == 'legacy' else '关'} | {metric} | {display(a)} | {display(b)} | {display(c)} | {rule_delta} | {vlm_delta} |"
                    )
                    deltas.append(
                        {
                            "leaderboard": board,
                            "model": model,
                            "backend": backend,
                            "profile": profile,
                            "metric": metric,
                            "raw": a,
                            "rules": b,
                            "vlm": c,
                            "rules_minus_raw": rules_gain,
                            "vlm_minus_rules": vlm_gain,
                        }
                    )
        lines.extend(
            [
                "",
                "edit 越低越好；准确率、TEDS、HeadTEDS 和 F1 越高越好。差值按原值相减，缺失项留空。",
                "",
            ]
        )
    lines += [
        "",
        "MinerU 3.1 原包已有跨页合并后留下的空表块，无法恢复原始逐页表格；该输入限制沿用。",
        "组合工程按默认流程重新组装结构，continues_prev 被保留为候选提示，部分原生续接没有被重现：4.x 标准版原生 176 条中，纯规则有 36 条、VLM 有 19 条未落在同一最终逻辑元素；4.x 高级版原生 183 条中分别有 37 条、15 条未重现。因此原始→组合结果的差值包含结构重组的影响。",
        "独立审计覆盖 243 份文档：规则与 VLM 的源片段一致、UTF-8 来源覆盖和唯一归属通过，活跃图表 details 均保留。记录见 [审计报告](audit-subagent/audit.md)。",
        "129 篇只有最终 Markdown，本次未伪造逐页块或坐标以运行结构组合。",
        "",
    ]
    (root / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    write_json(root / "comparison.json", deltas)
    all_scores = [{"dataset_documents": 81, **r} for r in combined_rows] + [
        {"dataset_documents": 129, **normalize_report_metrics(r, r["backend"])}
        for r in read_json(BASE / "combined/129/summary.json")
    ]
    write_json(root / "all-scores.json", all_scores)
    with (root / "all-scores.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, list(dict.fromkeys(k for r in all_scores for k in r)))
        writer.writeheader()
        writer.writerows(all_scores)
    records = [read_json(p) for p in (root / "composed").glob("*/*/benchmark-export.json")]
    assert len(records) == 243 and len(all_scores) == 66
    assert sum(r.get("agentbuilder_overall") is not None for r in all_scores) == 30
    assert all(
        r.get("agentbuilder_overall") is None for r in all_scores if r["backend"] != "OmniDocBench"
    )
    assert all(
        r.get("historical_weighted_overall") is not None
        for r in all_scores
        if r["backend"] == "legacy_compat"
    )
    assert all(r["status"] in {"ok", "no_candidates"} for r in records)
    assert all(
        r["audit"]["source_coverage"] and r["rules_audit"]["source_coverage"] for r in records
    )
    write_json(
        root / "verification.json",
        {
            "composition_documents": 243,
            "all_source_audits_passed": True,
            "vlm_calls": sum(r["model_calls"] for r in records),
            "vlm_no_candidates": sum(r["status"] == "no_candidates" for r in records),
            "new_experiments": 12,
            "evaluators_per_experiment": list(BACKENDS),
            "new_score_reports": 24,
            "combined_score_rows": 66,
            "agentbuilder_rows": 30,
            "agentbuilder_only_from_omnidocbench": True,
            "mpdocbench_rows_without_agentbuilder": 30,
            "historical_non_leaderboard_rows": 6,
            "old_mineru_excluded": "MinerU" not in {r["model"] for r in all_scores},
            "ground_truth_used_for_composition": False,
        },
    )
    report = bundle.write_comparison(BASE, read_json(BASE / "preparation.json"))
    print(f"COMPLETE {report}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=PROJECT / "artifacts/runs/compose-20261103")
    parser.add_argument(
        "--phase", choices=("pilot", "compose", "evaluate", "report", "all"), default="all"
    )
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--eval-jobs", type=int, default=3)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    write_json(
        root / "plan.json",
        {
            "models": MODELS,
            "treatments": TREATMENTS,
            "profiles": ["standard", "legacy"],
            "evaluators_per_experiment": BACKENDS,
            "new_experiments": 12,
            "new_score_reports": 24,
            "dataset_documents": 81,
            "old_mineru_excluded": True,
            "vlm": "DeepSeek Flash with page images; max 12 previews per document",
            "uses_gt_for_composition": False,
        },
    )
    if args.phase in ("pilot", "compose", "all"):
        compose_all(root, args.jobs, args.phase == "pilot")
    if args.phase in ("evaluate", "all"):
        evaluate_all(root, args.eval_jobs)
    if args.phase in ("report", "all"):
        build_report(root)


if __name__ == "__main__":
    main()
