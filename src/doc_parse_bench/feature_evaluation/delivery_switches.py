"""Evidence and metrics for appendix and header/footer delivery switches."""

from __future__ import annotations

import re
from base64 import b64decode
from binascii import Error as Base64Error
from functools import lru_cache
from hashlib import sha256
from pathlib import PurePosixPath

from bs4 import BeautifulSoup

from ..mineru_middle import _bbox, pdf_info_to_document
from ..schema import Block, Page
from .feature_eval import _iou
from .feature_rubric import EDGE_TYPES, _coverage, _edge_value, _measure, _protection, _text
from .legacy129.build_report import IMAGE_DATA, INLINE_MATH, MARKDOWN
from .legacy129.score_pilot_switches import _blocks, _overlaps_reference

_GROUPS = {
    "appendix": ("both_off", "appendix_off"),
    "header_footer": ("header_footer_on", "both_off"),
}
_FILTERS = {"appendix": "keep_appendix", "header_footer": "keep_header_footer"}
_PAGE_RANGE_DASH = re.compile(r"(?<=\d)[‐‑‒–—―](?=\d)")


def _capture(case: dict, group: str, variant: dict) -> str | None:
    meta = variant["meta"]
    source = meta.get("source", {})
    key = "capture_sha256" if group == "both_off" else "base_capture_sha256"
    capture = source.get(key)
    if (
        meta.get("document_id", case["document_id"]) != case["document_id"]
        or meta.get("variant", group) != group
        or source.get("base_group", "both_off") != "both_off"
        or source.get("page_match") is False
        or not isinstance(capture, str)
        or not capture.strip()
    ):
        return None
    return capture


@lru_cache(maxsize=8)
def _rendered(markdown: str) -> tuple[str, frozenset[str], frozenset[str]]:
    def image_digest(match):
        try:
            payload = b64decode(match[0].split(",", 1)[1], validate=True)
        except Base64Error:
            return "delivery-image-invalid"
        return "delivery-image-" + sha256(payload).hexdigest()

    html = MARKDOWN.render(IMAGE_DATA.sub(image_digest, markdown))
    soup = BeautifulSoup(html, "html.parser")
    paths = frozenset(tag["src"] for tag in soup.find_all("img", src=True))
    hashes = frozenset(
        path.removeprefix("delivery-image-") for path in paths if path.startswith("delivery-image-")
    )
    return _text(INLINE_MATH.sub(r"\1", soup.get_text(" "))), paths, hashes


def _payload_text(block: Block) -> str:
    payload = (
        block.html
        or block.text
        or "".join(
            span.get("text") or span.get("content") or span.get("html") or ""
            for span in block.metadata.get("spans", [])
            if span.get("type") != "image" and span.get("generated") is not True
        )
    )
    if "<" in payload:
        payload = BeautifulSoup(payload, "html.parser").get_text(" ")
    return _text(payload)


def _delivered_image(block: Block, variant: dict) -> bool:
    image_paths = [
        span["image_path"] for span in block.metadata.get("spans", []) if span.get("image_path")
    ]
    if not image_paths:
        return False
    _, paths, hashes = _rendered(variant["markdown"])
    assets = {entry["key"]: entry["sha256"] for entry in variant["meta"].get("assets", [])}
    return any(
        path in paths or assets.get(path, assets.get(PurePosixPath(path).name)) in hashes
        for path in image_paths
    )


def _table_continuation(block: dict) -> bool:
    return block["type"] == "table" and any(
        child["type"] == "table_body" and child.get("lines_deleted")
        for child in block.get("blocks", [])
    )


def _continued_table_hits(case: dict, page: Page, variant: dict, visible: str) -> set[str]:
    raw_pages = variant["raw_pages"]
    raw_page = raw_pages[page.number]
    blocks = raw_page.get("para_blocks", [])
    if not blocks or not _table_continuation(blocks[0]) or page.blocks[0] not in _blocks(page, case):
        return set()
    placeholder = blocks[0]
    sources = [
        source
        for source in raw_page.get("preproc_blocks", [])
        if source["type"] == "table"
        and source.get("index") == placeholder.get("index")
        and source.get("bbox") == placeholder.get("bbox")
    ]
    if len(sources) != 1:
        return set()
    source_page = pdf_info_to_document(
        [{**raw_page, "para_blocks": sources}], document_id=case["document_id"]
    ).pages[0]
    source_text = _payload_text(source_page.blocks[0])
    for number in range(page.number - 1, 0, -1):
        previous = raw_pages.get(number, {}).get("para_blocks", [])
        if not previous or previous[-1]["type"] != "table":
            break
        if _table_continuation(previous[-1]):
            if len(previous) == 1:
                continue
            break
        merged_text = _payload_text(variant["pages"][number].blocks[-1])
        if merged_text and merged_text in visible:
            return {
                anchor for anchor in case["anchors"]
                if _text(anchor) in source_text and _text(anchor) in merged_text
            }
        break
    return set()


def _anchors(case: dict, page: Page | None, variant: dict) -> list[str]:
    payloads = [_payload_text(block) for block in _blocks(page, case)]
    if page is not None and case.get("bbox"):
        payloads.extend(
            _text(child["text"])
            for block in page.blocks
            for child in block.metadata.get("nested_blocks", [])
            if child["type"].endswith("_caption") and _iou(case["bbox"], child["bbox"]) >= 0.2
        )
    page_text = "".join(payloads)
    visible, _, _ = _rendered(variant["markdown"])
    hits = {
        anchor
        for anchor in case["anchors"]
        if _text(anchor) in page_text and _text(anchor) in visible
    }
    if case["feature"] == "appendix" and page is not None and len(hits) < len(case["anchors"]):
        hits.update(_continued_table_hits(case, page, variant, visible))
    return [anchor for anchor in case["anchors"] if anchor in hits]


def _appendix_off(case: dict, page: Page | None, variant: dict) -> dict:
    if page is None:
        return {"residual": False, "residual_block_ids": []}
    visible, _, _ = _rendered(variant["markdown"])
    anchors = [_text(anchor) for anchor in case["anchors"] if _text(anchor) in visible]
    raw = variant["raw_pages"].get(case["page"], {})
    original = _original_margins(page, raw)
    residual = []
    for block in _blocks(page, case):
        if _kind(block, original) in EDGE_TYPES:
            continue
        payload = _payload_text(block)
        if (
            (payload and payload in visible)
            or _delivered_image(block, variant)
            or any(anchor in payload for anchor in anchors)
        ):
            residual.append(block.id)
    return {"residual": bool(residual), "residual_block_ids": residual}


def _original_margins(page: Page, *raw_pages: dict) -> dict:
    original = {}
    for raw in raw_pages:
        for key in ("preproc_blocks", "discarded_blocks", "para_blocks"):
            for block in raw.get(key, []):
                kind = block.get("_docbench_raw_type", block.get("type"))
                if kind in EDGE_TYPES and block.get("index") is not None:
                    box = _bbox(block.get("bbox"), page.width, page.height)
                    if box:
                        original[block["index"], tuple(box)] = kind
    return original


def _kind(block: Block, original: dict) -> str:
    return original.get(
        (block.metadata.get("native_index"), tuple(block.bbox or [])),
        block.metadata.get("raw_type", block.type),
    )


def _normalize_page_range(text: str) -> str:
    return _PAGE_RANGE_DASH.sub("-", text)


def _margin_on(case: dict, page: Page | None, variant: dict, off_variant: dict | None) -> dict:
    visible, _, _ = _rendered(variant["markdown"])
    number = case["page"]
    raw_pages = [
        product["raw_pages"].get(number, {}) for product in (variant, off_variant) if product
    ]
    original = _original_margins(page, *raw_pages) if page else {}
    delivered, correct, extras = [], {}, []
    for block in page.blocks if page else []:
        kind = _kind(block, original)
        text = _payload_text(block)
        image = _delivered_image(block, variant)
        if not image and (not text or text not in visible):
            continue
        references = sorted(
            (
                unit
                for unit in case["blocks"]
                if _overlaps_reference(unit["bbox"], block)
                and (kind not in EDGE_TYPES or unit["type"] == kind)
                and (not unit["type"].endswith("_image") or _iou(unit["bbox"], block.bbox) >= 0.5)
            ),
            key=lambda unit: (unit["bbox"][1], unit["bbox"][0]),
        )
        prediction = {"text": text, "image_available": image}
        matches = [
            unit
            for unit in references
            if _edge_value(prediction, unit["type"])
            == _edge_value(unit | {"image_available": True}, unit["type"])
        ]
        if (
            len(references) > 1
            and kind in {"header", "footer"}
            and text == "".join(_text(unit["text"]) for unit in references)
        ):
            matches = references
        else:
            if not matches and text:
                footer_text = _normalize_page_range(text)
                matches = [
                    unit
                    for unit in references
                    if unit["type"] == "footer"
                    and _normalize_page_range(_text(unit["text"])) == footer_text
                ]
            if len(matches) != 1:
                matches = []
        if kind not in EDGE_TYPES and not matches:
            continue
        source_ids = [unit["id"] for unit in matches if unit["id"] not in correct]
        delivered.append(
            {
                "id": block.id,
                "type": kind,
                "image_available": image,
                "text": block.text,
                "source_ids": source_ids,
            }
        )
        correct.update(dict.fromkeys(source_ids, block.id))
        if not source_ids:
            extras.append(block.id)
    return {
        "tp": len(correct),
        "fp": len(extras),
        "fn": len(case["blocks"]) - len(correct),
        "matches": correct,
        "false_positive_ids": extras,
        "blocks": delivered,
    }


def _margin_off(case: dict, page: Page | None, variant: dict) -> dict:
    visible, _, _ = _rendered(variant["markdown"])
    footer_visible = _normalize_page_range(visible)
    raw = variant["raw_pages"].get(case["page"], {})
    original = _original_margins(page, raw) if page else {}
    remaining = {}
    for block in page.blocks if page else []:
        text = _payload_text(block)
        kind = _kind(block, original)
        for unit in case["blocks"]:
            unit_id = unit["id"]
            if unit_id in remaining or not _overlaps_reference(unit["bbox"], block):
                continue
            if unit["type"].endswith("_image"):
                residual = _iou(unit["bbox"], block.bbox) >= 0.5 and _delivered_image(
                    block, variant
                )
            else:
                target = _text(unit["text"])
                if unit["type"] == "footer":
                    target = _normalize_page_range(target)
                    text_match = target in _normalize_page_range(text) and target in footer_visible
                else:
                    same_text = target == text if unit["type"] == "page_number" else target in text
                    text_match = same_text and target in visible
                tagged_match = (
                    text
                    and kind == unit["type"]
                    and text in visible
                    and _iou(unit["bbox"], block.bbox) >= 0.5
                )
                residual = tagged_match or (target and text_match)
            if residual:
                remaining[unit_id] = block.id
    return {"residual_ids": list(remaining), "matches": remaining}


def _retention(case: dict, page: Page | None, variant: dict) -> dict:
    hits = _anchors(case, page, variant)
    misses = [anchor for anchor in case["anchors"] if anchor not in hits]
    return {"anchor_hits": hits, "anchor_misses": misses, "retained": not misses}


def _state(evidence: dict) -> str:
    return (
        "complete" if evidence["retained"] else "partial" if evidence["anchor_hits"] else "missing"
    )


def observe_switch(case: dict, variants: dict) -> dict:
    """Observe a formal GT case. Omit unavailable groups, or pass {} if all are missing."""
    feature = case["feature"]
    on_group, off_group = _GROUPS[feature]
    on, off = variants.get(on_group), variants.get(off_group)
    protected = case.get("protected", False)
    number = case["page"]
    units = len(case["blocks"]) if feature == "header_footer" and not protected else 1
    row = {
        **{key: case[key] for key in ("id", "document_id", "page", "feature")},
        "protected": protected,
        "expected_units": units,
        "status": "pending",
        "paired": False,
        "on_page_present": number in on["pages"] if on is not None else None,
        "off_page_present": number in off["pages"] if off is not None else None,
        "on": None,
        "off": None,
    }
    captures = {}
    filters = []
    for group, variant, enabled in ((on_group, on, True), (off_group, off, False)):
        if variant is None:
            continue
        captures[group] = _capture(case, group, variant)
        config = variant["meta"].get("filters", {})
        if config.get(_FILTERS[feature], enabled) is not enabled:
            return row | {"reason": "switch_metadata_mismatch"}
        if config:
            filters.append(
                {name: value for name, value in config.items() if name != _FILTERS[feature]}
            )
    row["captures"] = captures
    if not captures:
        return row | {"reason": "archive_variants_unavailable"}
    if None in captures.values() or len(set(captures.values())) != 1:
        return row | {"reason": "capture_pair_unverified"}
    if len(filters) == 2 and filters[0] != filters[1]:
        return row | {"reason": "switch_metadata_mismatch"}

    if on is not None:
        page = on["pages"].get(number)
        row["on"] = (
            _retention(case, page, on)
            if protected or feature == "appendix"
            else _margin_on(case, page, on, off)
        )
    if off is not None:
        page = off["pages"].get(number)
        if protected:
            row["off"] = _retention(case, page, off)
        elif feature == "appendix":
            row["off"] = _appendix_off(case, page, off)
        else:
            row["off"] = _margin_off(case, page, off)
    if on is None or off is None:
        return row | {"reason": "archive_variant_unavailable"}

    row["paired"] = True
    if protected:
        states = {f"{side}_state": _state(row[side]) for side in ("on", "off")}
        outcome = _protection(states)
        if states["on_state"] == states["off_state"] == "missing":
            outcome = "delivery_miss"
        row.update(states, protection_status=outcome)
        row["status"] = {"intact": "usable", "delivery_miss": "missing"}.get(outcome, "partial")
    elif feature == "appendix":
        row["status"] = (
            "usable"
            if row["on"]["retained"] and not row["off"]["residual"]
            else "partial"
            if row["on"]["anchor_hits"]
            else "missing"
        )
    else:
        clean = not (row["on"]["fp"] or row["on"]["fn"] or row["off"]["residual_ids"])
        row["status"] = "usable" if clean else "partial" if row["on"]["blocks"] else "missing"
    return row


def _percent(numerator: int, denominator: int) -> float | None:
    return 100 * numerator / denominator if denominator else None


def summarize_switch(feature: str, rows: list[dict]) -> dict:
    """Summarize every observation for one feature, including pending observations.

    Rates are percentages over observed units. Coverage uses all GT units, including
    those in pending rows. Protection cases have their own counts.
    """
    if feature not in _GROUPS:
        raise ValueError(f"Unknown delivery switch: {feature}")
    targets = [row for row in rows if not row["protected"]]
    protections = [row for row in rows if row["protected"]]
    on = [row["on"] for row in targets if row.get("on") is not None]
    off = [row["off"] for row in targets if row.get("off") is not None]
    total = sum(row["expected_units"] for row in targets)
    paired = sum(row["expected_units"] for row in targets if row.get("paired"))
    deleted = [
        row["id"]
        for row in protections
        if row.get("protection_status") in {"deletion_on", "deletion_off"}
    ]
    delivery_misses = [
        row["id"] for row in protections if row.get("protection_status") == "delivery_miss"
    ]
    result = {
        "paired_coverage": _coverage(total, paired),
        "protection": {
            "expected": len(protections),
            "paired": sum(bool(row.get("paired")) for row in protections),
            "intact": sum(row.get("protection_status") == "intact" for row in protections),
            "confirmed_deletions": len(deleted),
            "confirmed_deletion_ids": deleted,
            "delivery_misses": len(delivery_misses),
            "delivery_miss_ids": delivery_misses,
        },
    }
    if feature == "appendix":
        retained = sum(evidence["retained"] for evidence in on)
        residual = sum(evidence["residual"] for evidence in off)
        result["on"] = {
            "retained_pages": retained,
            "observed_pages": len(on),
            "expected_pages": total,
            "retention_rate": _percent(retained, len(on)),
        }
        result["off"] = {
            "residual_pages": residual,
            "clear_pages": len(off) - residual,
            "residual_blocks": sum(len(evidence["residual_block_ids"]) for evidence in off),
            "observed_pages": len(off),
            "expected_pages": total,
            "residual_rate": _percent(residual, len(off)),
            "clear_rate": _percent(len(off) - residual, len(off)),
        }
    else:
        counts = {key: sum(evidence[key] for evidence in on) for key in ("tp", "fp", "fn")}
        residual = sum(len(evidence["residual_ids"]) for evidence in off)
        observed = sum(row["expected_units"] for row in targets if row.get("off") is not None)
        result["on"] = _measure(**counts) | {
            "observed_units": counts["tp"] + counts["fn"],
            "expected_units": total,
        }
        result["off"] = {
            "residual_units": residual,
            "observed_units": observed,
            "expected_units": total,
            "residual_rate": _percent(residual, observed),
        }
    return result
