"""Evaluate final P2T delivery on independent, source-bound feature case lists."""

import base64
import json
from collections import Counter, defaultdict
from hashlib import sha256 as digest
from math import isclose
from zipfile import ZipFile

from bs4 import BeautifulSoup

from ..io import fresh_directory, read_json, sha256, write_json
from ..mineru_middle import pdf_info_to_document
from .delivery_charts import chart_label_matches, observe_chart, summarize_chart
from .delivery_images import observe_image, summarize_image
from .delivery_switches import observe_switch, summarize_switch
from .feature_eval import _iou
from .legacy129 import score_image_supplement as visual
from .legacy129.build_report import IMAGE_DATA

SCHEMA = "feature-delivery-v1"
GROUPS = {
    "appendix": ("both_off", "appendix_off"),
    "header_footer": ("header_footer_on", "both_off"),
    "image": ("image_only",),
    "chart": ("both_on",),
}
TITLES = {"appendix": "附录", "header_footer": "页眉页脚", "image": "图片与印章", "chart": "图表"}
VISUAL_TYPES = visual.VISUAL | {"table", "image_block"}
TEXT_TYPES = {"text", "list", "title", "heading"}


def _load_variant(archive, prefix, document, page_count, group):
    folder = f"{prefix}/final/{group}"
    names = (f"{folder}/meta.json", f"{folder}/final.md", f"{folder}/middle_json.json")
    if not all(name in archive.NameToInfo for name in names):
        return None
    meta, final, middle = (archive.read(name) for name in names)
    meta = json.loads(meta)
    filters = meta["filters"]
    expected_filters = {
        "image_analysis": "true" if group in {"image_only", "both_on"} else "false",
        "chart_analysis": group == "both_on",
        "keep_appendix": group != "appendix_off",
        "keep_header_footer": group == "header_footer_on",
        "title_rules": False,
    }
    if (
        meta["document_id"] != document
        or meta["variant"] != group
        or not meta["relevel_applied"]
        or any(filters[key] != value for key, value in expected_filters.items())
        or digest(final).hexdigest() != meta["markdown_sha256"]
        or digest(middle).hexdigest() != meta["middle_json_sha256"]
    ):
        raise ValueError(f"{document}/{group} 的开关或成品哈希不符")
    raw = json.loads(middle)["pdf_info"]
    pages = pdf_info_to_document(raw, document_id=document).pages
    physical = [page.number for page in pages]
    expected = list(range(1, page_count + 1))
    if (
        meta["pages"] != len(physical)
        or (group != "appendix_off" and physical != expected)
        or not set(physical) <= set(expected)
    ):
        raise ValueError(f"{document}/{group} 的物理页码与来源不符")
    return {
        "meta": meta,
        "markdown": final.decode(),
        "pages": {page.number: page for page in pages},
        "raw_pages": {page["page_idx"] + 1: page for page in raw},
    }


def _area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _inside(block, target):
    intersection = [
        max(block[0], target[0]),
        max(block[1], target[1]),
        min(block[2], target[2]),
        min(block[3], target[3]),
    ]
    return _area(intersection) >= 0.8 * _area(block) > 0


def _source_candidates(case, page):
    nearby = []
    for block in page.blocks:
        if not block.bbox:
            continue
        score = _iou(case["bbox"], block.bbox)
        if (
            case.get("sub_type") == "seal"
            and block.type == "table"
            and score < 0.5
            and not _inside(block.bbox, case["bbox"])
        ):
            continue
        is_visual = block.type in VISUAL_TYPES or block.metadata.get("source_type") in VISUAL_TYPES
        inside = _inside(block.bbox, case["bbox"])
        if (inside and block.type in TEXT_TYPES) or (
            is_visual and (inside or score >= 0.15 or _in_reviewed_container(case, block))
        ):
            nearby.append(block)
    return nearby


def _in_reviewed_container(case, block):
    container = case.get("container_bbox")
    return bool(container and _inside(case["bbox"], block.bbox) and _inside(block.bbox, container))


def _shared_seal_text(case, block, fragments):
    if case.get("sub_type") != "seal":
        return None
    fields = {field["key"]: field["text"] for field in case.get("fields", [])}
    number, purpose = fields.get("registration_number"), fields.get("purpose")
    if not (number and purpose):
        return None
    matches = []
    for fragment in fragments:
        lines = fragment.splitlines()
        for before, current in zip(lines, lines[1:]):
            if (
                visual.visible_text(before) == visual.visible_text(purpose)
                and current.strip() == number
            ):
                matches.append(f"{before}\n{current}")
    return matches[0] if len(matches) == 1 else None


def _content_matches(case, fragments):
    if not fragments:
        return (0, 0)
    if case["feature"] == "chart":
        return chart_label_matches(case, fragments)
    row = observe_image(case, ["\n".join(fragments)], False, set())
    return (len(row["text_hits"]) + row["edges_matched"], 0)


def _best_owner(block, cases, fragments, merged_sources):
    ranked = []
    for case in cases:
        overlap = _iou(case["bbox"], block.bbox)
        strong = (
            (overlap >= 0.5 and case["id"] not in merged_sources)
            or _inside(block.bbox, case["bbox"])
            or _in_reviewed_container(case, block)
        )
        content = _content_matches(case, fragments) if len(cases) > 1 or not strong else (0, 0)
        if strong or any(content):
            ranked.append((content, strong, overlap, case["id"]))
    if not ranked:
        return None
    ranked.sort(key=lambda candidate: candidate[:3], reverse=True)
    content, strong, overlap, case_id = ranked[0]
    if len(ranked) > 1:
        next_content, next_strong, next_overlap, next_id = ranked[1]
        shared_container = {case_id, next_id} <= merged_sources
        same_overlap = isclose(overlap, next_overlap, abs_tol=1e-6)
        if content == next_content and strong == next_strong and (shared_container or same_overlap):
            return None
    return case_id


def _table_signature(table):
    return tuple(
        tuple(
            visual.visible_text(cell.get_text())
            for cell in row.find_all(["td", "th"], recursive=False)
        )
        for row in table.find_all("tr")
    )


def _observe_visual(cases, variant):
    decoded = variant["markdown"]
    assets = {asset["key"]: asset["sha256"] for asset in variant["meta"]["assets"]}
    embedded = {
        digest(base64.b64decode(match.group().partition(",")[2])).hexdigest()
        for match in IMAGE_DATA.finditer(decoded)
    }
    markdown = IMAGE_DATA.sub("", decoded)
    normalized = visual.visible_text(markdown)
    delivered_tables = None
    candidates = {}
    source_blocks = {}
    possible_owners = defaultdict(list)
    for case in cases:
        blocks = _source_candidates(case, variant["pages"][case["page"]])
        candidates[case["id"]] = blocks
        for block in blocks:
            source_blocks[block.id] = block
            possible_owners[block.id].append(case)

    attributed = defaultdict(dict)
    image_available = {}
    has_body = {}
    for block in source_blocks.values():
        image_available[block.id] = bool(visual.image_hashes(block, assets) & embedded)
        fragments = [text for _, text in visual.body_fragments(block) if text]
        has_body[block.id] = bool(fragments)
        if block.html and block.type == "table":
            fragments.append(block.html)
        verified = [
            text
            for text in fragments
            if (visible := visual.visible_text(text)) and visible in normalized
        ]
        if block.type == "table" and not verified:
            for fragment in fragments:
                table = BeautifulSoup(fragment, "html.parser").find("table")
                if table is None:
                    continue
                if delivered_tables is None:
                    delivered_tables = defaultdict(list)
                    for delivered in BeautifulSoup(markdown, "html.parser").find_all("table"):
                        delivered_tables[_table_signature(delivered)].append(delivered)
                matching = delivered_tables.get(_table_signature(table), [])
                if len(matching) == 1:
                    verified.append(str(matching[0]))
        owners = possible_owners[block.id]
        enclosed = {
            case["id"]
            for case in owners
            if _inside(case["bbox"], block.bbox) and not _inside(block.bbox, case["bbox"])
        }
        merged_sources = enclosed if len(enclosed) > 1 else set()
        if merged_sources and block.type in {"image", "seal"}:
            seals = {
                case["id"]: text
                for case in owners
                if case["id"] in merged_sources
                and (text := _shared_seal_text(case, block, verified)) is not None
            }
            counts = Counter(seals.values())
            unique_seals = {case_id: text for case_id, text in seals.items() if counts[text] == 1}
            if unique_seals:
                for case_id, text in unique_seals.items():
                    attributed[case_id][block.id] = [text]
                continue
        case_id = _best_owner(block, owners, verified, merged_sources)
        if case_id is not None:
            attributed[case_id][block.id] = verified

    observations = {}
    for case in cases:
        case_id = case["id"]
        blocks = candidates[case_id]
        assigned = attributed[case_id]
        payloads, available, subtypes = [], False, set()
        for block in blocks:
            if block.id not in assigned:
                continue
            subtypes.add(block.metadata.get("sub_type") or block.type)
            available |= image_available[block.id]
            verified = assigned[block.id]
            if case["feature"] == "chart":
                payloads.extend(verified)
            elif verified:
                payloads.append("\n".join(verified))
        merged_image_only = (
            not assigned
            and len(blocks) == 1
            and blocks[0].type == "image"
            and _inside(case["bbox"], blocks[0].bbox)
            and not has_body[blocks[0].id]
            and image_available[blocks[0].id]
        )
        photo_preserved = (
            merged_image_only
            and case.get("sub_type") == "natural_image"
            and not case.get("text_anchors", case.get("fields", []))
            and not case.get("relations")
        )
        chart_without_table = merged_image_only and case["feature"] == "chart"
        if blocks and not assigned and not (photo_preserved or chart_without_table):
            row = {"status": "pending", "reason": "source_attribution"}
        elif assigned and not payloads and not available:
            row = {"status": "pending", "reason": "final_content_attribution"}
        elif case["feature"] == "image":
            row = observe_image(case, payloads, available or photo_preserved, subtypes)
            if photo_preserved:
                row["reason"] = "embedded_merged_image"
        else:
            row = observe_chart(case, list(dict.fromkeys(payloads)))
            if chart_without_table:
                row["reason"] = "merged_image_without_table"
        if case["feature"] == "image":
            row["expected_subtype"] = case["sub_type"]
        observations[case_id] = row | {
            "block_ids": [block.id for block in blocks if block.id in assigned],
            "candidate_block_ids": [block.id for block in blocks],
            "capture_sha256": variant["meta"]["source"]["capture_sha256"],
        }
    return observations


def _evaluate(archive, model, cases, sources):
    by_document = defaultdict(lambda: defaultdict(list))
    for case in cases:
        by_document[case["document_id"]][case["feature"]].append(case)
    for document, features in by_document.items():
        prefix = f"{model}/documents/{document}"
        manifest = f"{prefix}/document.json"
        if manifest not in archive.NameToInfo:
            for feature_cases in features.values():
                for case in feature_cases:
                    if case["feature"] in {"appendix", "header_footer"}:
                        yield case, observe_switch(case, {})
                    else:
                        yield case, {"status": "pending", "reason": "document_products_missing"}
            continue
        source = sources[document]
        actual = json.loads(archive.read(manifest))
        page_count = actual["source_pages"]
        if (
            actual["document_id"] != document
            or actual["pdf_sha256"] != source["pdf_sha256"]
            or ("pages" in source and source["pages"] != page_count)
        ):
            raise ValueError(f"{document} 的 PDF 身份与样本清单不符")
        groups = {group for feature in features for group in GROUPS[feature]}
        variants = {
            group: _load_variant(archive, prefix, document, page_count, group)
            for group in sorted(groups)
        }
        variants = {group: value for group, value in variants.items() if value is not None}
        for feature, feature_cases in features.items():
            group = GROUPS[feature][0]
            if feature in {"image", "chart"} and group in variants:
                observations = _observe_visual(feature_cases, variants[group])
            else:
                observations = {}
            for case in feature_cases:
                if feature in {"appendix", "header_footer"}:
                    row = observe_switch(case, variants)
                else:
                    row = observations.get(
                        case["id"], {"status": "pending", "reason": "variant_missing"}
                    )
                yield case, row


def _summaries(rows):
    summaries = {}
    for feature in GROUPS:
        selected = [row for row in rows if row["feature"] == feature]
        statuses = Counter(row["status"] for row in selected)
        planned = len(selected)
        scored = planned - statuses["pending"]
        if feature == "image":
            details = summarize_image(selected)
        elif feature == "chart":
            details = summarize_chart([row for row in selected if "structure" in row])
        else:
            details = summarize_switch(feature, selected)
            protection = details["protection"]
            protection["acceptance"] = (
                "failed"
                if protection["confirmed_deletions"]
                else "pending"
                if protection["paired"] < protection["expected"]
                else "clear"
            )
        summaries[feature] = {
            "statuses": {key: statuses[key] for key in ("usable", "partial", "missing", "pending")},
            "planned_cases": planned,
            "scored_cases": scored,
            "planned_pdfs": len({row["pdf_sha256"] for row in selected}),
            "scored_pdfs": len(
                {row["pdf_sha256"] for row in selected if row["status"] != "pending"}
            ),
            "usable_rate_on_scored": 100 * statuses["usable"] / scored if scored else None,
            "details": details,
        }
    return summaries


def evaluate_feature_delivery(gt_path, archive_path, model, output):
    gt = read_json(gt_path)
    if gt["schema_version"] != SCHEMA:
        raise ValueError(f"新版四功能样本清单须使用 {SCHEMA}")
    sources = {row["document_id"]: row for row in gt["documents"]}
    cases = [case for case in gt["cases"] if not case.get("diagnostic_only")]
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("新版样本清单存在重复 case ID")
    with ZipFile(archive_path) as archive:
        if not any(name.startswith(f"{model}/documents/") for name in archive.namelist()):
            raise ValueError(f"ZIP 中未找到模型目录 {model}")
        rows = [
            row
            | {
                "id": case["id"],
                "document_id": case["document_id"],
                "page": case["page"],
                "feature": case["feature"],
                "pdf_sha256": sources[case["document_id"]]["pdf_sha256"],
            }
            for case, row in _evaluate(archive, model, cases, sources)
        ]
    metrics = {
        "schema_version": SCHEMA,
        "model": model,
        "gt_sha256": sha256(gt_path),
        "products_sha256": sha256(archive_path),
        "features": _summaries(rows),
    }
    observed_by_doc = defaultdict(list)
    for row in rows:
        if row["feature"] == "appendix" and row.get("paired"):
            observed_by_doc[row["document_id"]].append(row)
    cutoffs = {}
    for document, start in gt.get("appendix_start_pages", {}).items():
        observed = observed_by_doc[document]
        if not observed:
            continue
        cutoffs[document] = {
            "expected_start": start,
            "first_missing_tested_page": min(
                (row["page"] for row in observed if not row["off_page_present"]), default=None
            ),
            "pages_retained_at_or_after_start": sorted(
                row["page"] for row in observed if row["page"] >= start and row["off_page_present"]
            ),
        }
    metrics["appendix_cutoffs"] = cutoffs
    output = fresh_directory(output)
    write_json(output / "metrics.json", metrics)
    write_json(output / "cases.json", rows)
    report = [
        f"# {model} 四专项成品评测",
        "",
        "| 专项 | 可用 | 部分可用 | 未交付 | 待核 | 可判 / 计划 | PDF 可判 / 计划 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for feature, summary in metrics["features"].items():
        statuses = " | ".join(str(count) for count in summary["statuses"].values())
        report.append(
            f"| {TITLES[feature]} | {statuses} | {summary['scored_cases']} / {summary['planned_cases']} "
            f"| {summary['scored_pdfs']} / {summary['planned_pdfs']} |"
        )
    report.extend(["", "各专项分项指标和逐条证据见 `metrics.json` 与 `cases.json`。", ""])
    (output / "report.md").write_text("\n".join(report), encoding="utf-8")
    return metrics
