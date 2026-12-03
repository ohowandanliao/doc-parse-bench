import json
from hashlib import sha256

import pytest

from doc_parse_bench.feature_evaluation.delivery_switches import observe_switch, summarize_switch
from doc_parse_bench.mineru_middle import pdf_info_to_document


def _case(feature, document="bc_003", page=15, **truth):
    return {
        "id": f"{document}:{page}:{feature}",
        "document_id": document,
        "page": page,
        "feature": feature,
        **truth,
    }


def _block(text, index=0, bbox=(100, 100, 300, 130), kind="text", **span):
    return {
        "index": index,
        "bbox": list(bbox),
        "type": kind,
        "lines": [{"spans": [{"type": "text", "content": text, **span}]}],
    }


def _variant(case, group, markdown, blocks=None, *, discarded=(), capture="same"):
    raw = (
        []
        if blocks is None
        else [
            {
                "page_idx": case["page"] - 1,
                "page_size": [1000, 1000],
                "para_blocks": blocks,
                "discarded_blocks": list(discarded),
            }
        ]
    )
    source = (
        {"capture_sha256": capture}
        if group == "both_off"
        else {
            "base_group": "both_off",
            "base_capture_sha256": capture,
        }
    )
    doc = pdf_info_to_document(raw, document_id=case["document_id"])
    return {
        "pages": {page.number: page for page in doc.pages},
        "markdown": markdown,
        "raw_pages": {page["page_idx"] + 1: page for page in raw},
        "meta": {
            "document_id": doc.id,
            "variant": group,
            "source": source,
            "filters": {
                "keep_appendix": group != "appendix_off",
                "keep_header_footer": group == "header_footer_on",
            },
        },
    }


@pytest.mark.parametrize(("document", "page"), [("bc_003", 15), ("bc_003", 35), ("bc_017", 38)])
def test_appendix_retention_and_cutoff_are_independent(document, page):
    case = _case("appendix", document, page, anchors=["附录 A", "内容"])
    on = _variant(case, "both_off", "# 附录 A\n\n**内容**", [_block("附录 A"), _block("内容", 1)])
    cut = _variant(case, "appendix_off", "正文")
    row = observe_switch(case, {"both_off": on, "appendix_off": cut})
    assert row["status"] == "usable"
    assert row["on_page_present"] is True and row["off_page_present"] is False
    assert row["on"]["retained"] and not row["off"]["residual"]
    assert json.loads(json.dumps(row)) == row


@pytest.mark.parametrize("in_merged_table", [True, False])
def test_appendix_continued_table_requires_delivery_in_the_linked_table(in_merged_table):
    case = _case("appendix", anchors=["identityId"])

    def table(content):
        return {
            "type": "table",
            "index": 0,
            "bbox": [100, 100, 300, 500],
            "blocks": [
                {
                    "type": "table_body",
                    "lines": [{"spans": [{"type": "table", "html": content}]}],
                }
            ],
        }

    merged = "<table><tr><td>字段</td></tr>"
    if in_merged_table:
        merged += "<tr><td>identityId</td></tr>"
    merged += "</table>"
    placeholder = table("")
    placeholder["blocks"][0].update(lines=[], lines_deleted=True)
    on = _variant(case, "both_off", merged + "\n\nidentityId", [placeholder])
    on["raw_pages"][15]["preproc_blocks"] = [table("<table><tr><td>identityId</td></tr></table>")]
    for number, blocks in ((13, [table(merged)]), (14, [placeholder])):
        earlier = _variant(case | {"page": number}, "both_off", "", blocks)
        on["raw_pages"].update(earlier["raw_pages"])
        on["pages"].update(earlier["pages"])
    cut = _variant(case, "appendix_off", "正文")

    row = observe_switch(case, {"both_off": on, "appendix_off": cut})

    assert row["on"]["retained"] is in_merged_table


def test_retained_appendix_page_requires_delivered_content_to_count_as_residual():
    case = _case("appendix", anchors=["附录 A", "功能点计数模板"])
    on = _variant(case, "both_off", "# 附录 A", [_block("附录 A 功能点计数模板")])
    page_number = _block("15", kind="page_number")
    latent = _block("只在 middle JSON 里的附录文字", 1)
    off = _variant(case, "appendix_off", "15", [page_number, latent])
    clear = observe_switch(case, {"both_off": on, "appendix_off": off})
    assert clear["off_page_present"] is True
    assert clear["on"]["anchor_misses"] == ["功能点计数模板"]
    assert clear["off"] == {"residual": False, "residual_block_ids": []}
    off["markdown"] += "\n\n只在 middle JSON 里的附录文字"
    residual = observe_switch(case, {"both_off": on, "appendix_off": off})
    assert residual["off"] == {"residual": True, "residual_block_ids": ["mineru.p15.0001"]}
    summary = summarize_switch("appendix", [residual, observe_switch(case, {})])
    assert summary["on"] == {
        "retained_pages": 0,
        "observed_pages": 1,
        "expected_pages": 2,
        "retention_rate": 0,
    }
    assert summary["off"]["residual_blocks"] == summary["off"]["residual_pages"] == 1
    assert summary["paired_coverage"] == {"planned": 2, "scored": 1, "missing": 1, "rate": 50}


def test_header_on_f1_and_off_residual_use_independent_gt_units():
    case = _case(
        "header_footer",
        blocks=[
            {"id": "header", "type": "header", "text": "Journal", "bbox": [0.1, 0.1, 0.3, 0.13]},
            {"id": "page", "type": "page_number", "text": "15", "bbox": [0.1, 0.9, 0.3, 0.93]},
        ],
    )
    released = _block("Journal")
    number = _block("１５", 1, (100, 900, 300, 930), "page_number")
    off = _variant(
        case,
        "both_off",
        "Journal\n\n15",
        [released, number],
        discarded=[released | {"type": "header"}],
    )
    on = _variant(
        case, "header_footer_on", "Journal\n\nExtra", [released, _block("Extra", 1, kind="footer")]
    )
    row = observe_switch(case, {"both_off": off, "header_footer_on": on})
    summary = summarize_switch("header_footer", [row])
    assert summary["on"] == {
        "tp": 1,
        "fp": 1,
        "fn": 1,
        "precision": 50,
        "recall": 50,
        "score": 50,
        "observed_units": 2,
        "expected_units": 2,
    }
    assert row["off"]["residual_ids"] == ["header", "page"]
    assert summary["off"] == {
        "residual_units": 2,
        "observed_units": 2,
        "expected_units": 2,
        "residual_rate": 100,
    }
    assert summarize_switch("header_footer", [row])["paired_coverage"]["rate"] == 100
    assert released["type"] == "text"


def test_image_margin_requires_its_asset_in_markdown():
    case = _case(
        "header_footer",
        blocks=[
            {"id": "logo", "type": "header_image", "bbox": [0.1, 0.1, 0.3, 0.13]},
        ],
    )
    original = _block("", kind="header_image", image_path="logo.png", type="image")
    on = _variant(case, "header_footer_on", "![](logo.png)", [original])
    off = _variant(case, "both_off", "[Reference](logo.png)", [original])
    row = observe_switch(case, {"both_off": off, "header_footer_on": on})
    assert row["on"]["matches"] == {"logo": "mineru.p15.0000"}
    assert row["off"]["residual_ids"] == []
    on["markdown"] = "![](data:image/png;base64,YWJj)"
    on["meta"]["assets"] = [{"key": "logo.png", "sha256": sha256(b"abc").hexdigest()}]
    row = observe_switch(case, {"both_off": off, "header_footer_on": on})
    assert row["on"]["tp"] == 1
    on["markdown"] = "![](data:image/png;base64,ZGVm)"
    row = observe_switch(case, {"both_off": off, "header_footer_on": on})
    assert row["on"]["fn"] == 1


@pytest.mark.parametrize(
    ("citation", "bbox", "expected_match"),
    [
        ("RSC Adv., 2020, 10, 17694-17701", (100, 900, 300, 930), True),
        ("RSC Adv., 2020, 10, 17694-17702", (100, 900, 300, 930), False),
        ("RSC Adv., 2020, 10, 17694-17701", (100, 100, 300, 130), False),
    ],
)
def test_footer_page_range_attribution_requires_same_digits_and_source_region(
    citation, bbox, expected_match
):
    case = _case(
        "header_footer",
        blocks=[
            {
                "id": "citation",
                "type": "footer",
                "text": "RSC Adv., 2020, 10, 17694–17701",
                "bbox": [0.1, 0.9, 0.3, 0.93],
            }
        ],
    )
    on = _variant(case, "header_footer_on", citation, [_block(citation, bbox=bbox, kind="footer")])
    off = _variant(case, "both_off", citation, [_block(citation, bbox=bbox)])
    row = observe_switch(case, {"both_off": off, "header_footer_on": on})
    assert (row["on"]["tp"], row["on"]["fp"], row["on"]["fn"]) == (
        (1, 0, 0) if expected_match else (0, 1, 1)
    )
    assert row["off"]["residual_ids"] == (["citation"] if expected_match else [])


def test_header_off_only_uses_reviewed_units_and_missing_archive_reduces_coverage():
    case = _case(
        "header_footer",
        blocks=[
            {"id": "header", "type": "header", "text": "Journal", "bbox": [0.1, 0.1, 0.3, 0.13]},
        ],
    )
    off = _variant(case, "both_off", "Journal", [_block("Journal")])
    row = observe_switch(case, {"both_off": off})
    pending = observe_switch(case | {"id": "other-case"}, {})
    summary = summarize_switch("header_footer", [row, pending])
    assert row["status"] == "pending" and row["on"] is None
    assert summary["on"]["score"] is None
    assert summary["off"]["residual_units"] == summary["off"]["observed_units"] == 1
    assert summary["paired_coverage"] == {"planned": 2, "scored": 0, "missing": 2, "rate": 0}


@pytest.mark.parametrize(
    ("document", "page", "text"),
    [
        ("bc_018", 5, "（以下无正文）"),
        ("bc_022", 1, "These authors contributed equally to this work."),
    ],
)
def test_protection_distinguishes_confirmed_deletion_from_both_sides_absent(document, page, text):
    case = _case("header_footer", document, page, protected=True, anchors=[text])
    printed = _block(text, kind="page_footnote")
    on = _variant(case, "header_footer_on", text, [printed])
    off = _variant(case, "both_off", "Body", [], discarded=[printed])
    deleted = observe_switch(case, {"both_off": off, "header_footer_on": on})
    assert deleted["protection_status"] == "deletion_off"
    on["markdown"] = "Body"
    missing = observe_switch(case, {"both_off": off, "header_footer_on": on})
    assert missing["status"] == "missing" and missing["paired"]
    assert missing["protection_status"] == "delivery_miss"
    summary = summarize_switch("header_footer", [deleted, missing])
    assert (
        summary["protection"]["confirmed_deletions"]
        == summary["protection"]["delivery_misses"]
        == 1
    )
    assert summary["on"]["score"] is None


def test_unavailable_and_mismatched_capture_do_not_produce_pair_evidence():
    case = _case("appendix", anchors=["独立正文"], protected=True)
    on = _variant(case, "both_off", "独立正文", [_block("独立正文")])
    off = _variant(case, "appendix_off", "", capture="different")
    single_side = observe_switch(case, {"both_off": on})
    assert single_side["status"] == "pending" and single_side["on"]["retained"]
    assert single_side["off_page_present"] is None and not single_side["paired"]
    pending = observe_switch(case, {"both_off": on, "appendix_off": off})
    assert pending["reason"] == "capture_pair_unverified" and pending["status"] == "pending"
    assert (
        summarize_switch("appendix", [single_side, pending])["protection"]["confirmed_deletions"]
        == 0
    )
