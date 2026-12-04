from hashlib import sha256

import pytest

from doc_parse_bench.feature_evaluation.delivery import _observe_visual
from doc_parse_bench.feature_evaluation.delivery_images import observe_image, summarize_image
from doc_parse_bench.schema import Block, Page


def test_image_content_survives_wrong_predicted_subtype_and_counts_partial():
    case = {
        "sub_type": "natural_image",
        "text_anchors": [
            {"text": "D1 D2 C58 C59 C41", "tokens": ["D1", "D2", "C58", "C59", "C41"]}
        ],
    }
    row = observe_image(case, ["A board marked D1, D2, C58, C59, and C410."], False, {"text_image"})
    assert row["status"] == "partial"
    assert row["text_hits"] == ["D1", "D2", "C58", "C59"]
    assert row["text_misses"] == ["C41"]
    assert row["observed_subtypes"] == ["text_image"]


def test_image_requires_source_language_and_correct_label_value_pairs():
    case = {
        "sub_type": "text_image",
        "text_anchors": [
            {"text": "System Time 00:32:12", "pair": ["System Time", "00:32:12"]},
            {"text": "疾病 2222", "pair": ["疾病", "2222"]},
        ],
    }
    translated = "系统时间 00:32:12\nDisease 2222"
    wrong_pair = "System Time: [2222]\n疾病 00:32:12"
    for text in (translated, wrong_pair):
        assert observe_image(case, [text], False, set())["status"] == "missing"
    table = "<table><tr><td>System Time</td><td>[00:32:12]</td></tr><tr><td>疾病</td><td>2222</td></tr></table>"
    assert observe_image(case, [table], False, set())["status"] == "usable"


def test_confirmed_bios_shortcut_aliases_match_the_same_anchor():
    anchors = [
        {"text": "←→ Select Menu", "aliases": ["↔ Select Menu"]},
        {"text": "Enter Select ▶ Sub-Menu", "aliases": ["Enter Select ► Sub-Menu"]},
    ]
    case = {"sub_type": "text_image", "text_anchors": anchors}
    row = observe_image(case, ["↔ Select Menu\nEnter Select ► Sub-Menu"], True, set())
    assert row["status"] == "usable"
    assert row["text_hits"] == [anchor["text"] for anchor in anchors]

    row = observe_image(case, ["↔ Select Menu\nEsc Select ► Sub-Menu"], True, set())
    assert row["text_misses"] == ["Enter Select ▶ Sub-Menu"]


def test_screenshot_reads_displayed_mermaid_labels_without_scoring_node_ids_as_text():
    case = {
        "sub_type": "text_image",
        "text_anchors": [
            {"text": "应用交付管理系统"},
            {"text": "AD7.0.7R2"},
            {"text": "InternalID"},
        ],
    }
    graph = (
        '```mermaid\ngraph TD\nInternalID["应用交付管理系统"] --> B["AD7.0.7R2 BUILD20190606"]\n```'
    )
    row = observe_image(case, [graph], True, {"flowchart"})
    assert row["status"] == "partial"
    assert row["text_hits"] == ["应用交付管理系统", "AD7.0.7R2"]
    assert row["text_misses"] == ["InternalID"]


def test_card_can_bind_the_value_above_its_label_only_when_specified():
    anchor = {"text": "疾病 2222", "pair": ["疾病", "2222"]}
    case = {"sub_type": "text_image", "text_anchors": [anchor]}
    transcribed = "2222\n疾病\n474\n症状"
    assert observe_image(case, [transcribed], False, set())["status"] == "missing"
    anchor["value_above"] = True
    assert observe_image(case, [transcribed], False, set())["status"] == "usable"
    assert observe_image(case, ["2222", "疾病"], False, set())["status"] == "usable"
    assert observe_image(case, ["2222\n症状\n474\n疾病"], False, set())["status"] == "missing"


def test_image_text_macro_average_counts_each_image_equally():
    rows = [
        {"status": "usable", "text_hits": ["text"] * 29},
        {"status": "missing", "text_hits": [], "text_misses": ["text"] * 2},
        {"status": "usable", "text_hits": []},
    ]
    summary = summarize_image(rows)
    assert summary["mean_image_text_recall"] == 50
    assert summary["images_with_text_anchors"] == 2


def test_visual_attribution_uses_body_not_adjacent_caption_or_shared_block():
    case = {
        "id": "board",
        "feature": "image",
        "page": 1,
        "bbox": [0.1, 0.1, 0.9, 0.9],
        "sub_type": "text_image",
        "fields": [{"key": "label", "text": "Printed"}],
    }
    block = Block(
        "block",
        "image",
        bbox=case["bbox"],
        metadata={
            "nested_blocks": [
                {"type": "image_body", "spans": [{"content": "A board"}]},
                {"type": "image_caption", "spans": [{"content": "Printed"}]},
            ],
        },
    )
    variant = {
        "markdown": "A board\n\nPrinted",
        "pages": {1: Page(1, [block])},
        "meta": {"assets": [], "source": {"capture_sha256": "capture"}},
    }
    assert _observe_visual([case], variant)["board"]["status"] == "missing"
    shared = _observe_visual([case, case | {"id": "another"}], variant)
    assert all(row["reason"] == "source_attribution" for row in shared.values())


def test_reviewed_container_can_deliver_text_from_scored_screenshot():
    case = {
        "id": "terminal",
        "page": 1,
        "feature": "image",
        "sub_type": "text_image",
        "bbox": [0.1, 0.1, 0.9, 0.35],
        "container_bbox": [0.1, 0.1, 0.9, 0.8],
        "text_anchors": [{"text": "下载安装包部署"}],
    }
    text = "Windows\n下载安装包部署"
    block = Block(
        "merged",
        "image",
        bbox=case["container_bbox"],
        metadata={
            "nested_blocks": [{"type": "image_body", "spans": [{"content": text}]}],
        },
    )
    variant = {
        "markdown": text,
        "pages": {1: Page(1, [block])},
        "meta": {"assets": [], "source": {"capture_sha256": "capture"}},
    }
    assert _observe_visual([case], variant)["terminal"]["status"] == "usable"


@pytest.mark.parametrize(("anchor", "winner"), [("Printed", "closest"), ("Other", "neighbor")])
def test_shared_image_uses_verified_text_then_iou(anchor, winner):
    closest = {
        "id": "closest",
        "feature": "image",
        "page": 1,
        "bbox": [0.1, 0.1, 0.5, 0.5],
        "sub_type": "text_image",
        "text_anchors": [{"text": anchor}],
    }
    neighbor = closest | {
        "id": "neighbor",
        "bbox": [0.2, 0.1, 0.7, 0.5],
        "text_anchors": [{"text": "Printed"}],
    }
    block = Block(
        "shared",
        "image",
        bbox=closest["bbox"],
        metadata={"nested_blocks": [{"type": "image_body", "spans": [{"content": "Printed"}]}]},
    )
    variant = {
        "markdown": "Printed",
        "pages": {1: Page(1, [block])},
        "meta": {"assets": [], "source": {"capture_sha256": "capture"}},
    }
    rows = _observe_visual([closest, neighbor], variant)
    assert rows == _observe_visual([neighbor, closest], variant)
    assert rows[winner]["status"] == "usable"
    assert rows[winner]["block_ids"] == ["shared"]
    loser = "closest" if winner == "neighbor" else "neighbor"
    assert rows[loser]["reason"] == "source_attribution"
    assert rows[loser]["block_ids"] == []

    variant["markdown"] = "The block text is absent here."
    rows = _observe_visual([closest, neighbor], variant)
    assert rows["closest"]["reason"] == "final_content_attribution"
    assert rows["neighbor"]["reason"] == "source_attribution"


def test_merged_seals_receive_only_their_own_numbered_text():
    cases = [
        {
            "id": case_id,
            "page": 1,
            "feature": "image",
            "sub_type": "seal",
            "bbox": bbox,
            "fields": [
                {"key": "purpose", "text": "合同专用章"},
                {"key": "registration_number", "text": number},
            ],
        }
        for case_id, bbox, number in (
            ("left", [0.1, 0.5, 0.35, 0.8], "42011910463892"),
            ("right", [0.5, 0.5, 0.75, 0.8], "33021110076089"),
        )
    ]
    text = "合同专用章\n42011910463892\n合同专用章\n33021110076089"
    image = Block(
        "merged",
        "image",
        bbox=[0.1, 0.5, 0.75, 0.8],
        metadata={"nested_blocks": [{"type": "image_body", "spans": [{"content": text}]}]},
    )
    variant = {
        "markdown": text,
        "pages": {1: Page(1, [image])},
        "meta": {"assets": [], "source": {"capture_sha256": "capture"}},
    }
    rows = _observe_visual(cases, variant)
    assert rows["left"]["text_hits"] == ["合同专用章", "42011910463892"]
    assert rows["right"]["text_hits"] == ["合同专用章", "33021110076089"]

    variant["markdown"] = "<table><tr><td>实物验收</td></tr></table>"
    variant["pages"] = {1: Page(1, [Block("table", "table", bbox=[0.1, 0.38, 0.75, 0.65])])}
    rows = _observe_visual(cases, variant)
    assert all(row["status"] == "missing" for row in rows.values())


def test_rendered_table_still_delivers_text_when_its_qr_asset_changes():
    case = {
        "id": "label",
        "page": 1,
        "feature": "image",
        "sub_type": "text_image",
        "bbox": [0.1, 0.1, 0.9, 0.5],
        "text_anchors": [{"text": "A001018635"}],
    }
    html = '<table><tr><td>A001018635</td><td><img src="qr.jpg"></td></tr></table>'
    block = Block(
        "label-table",
        "table",
        bbox=case["bbox"],
        metadata={"nested_blocks": [{"type": "table_body", "spans": [{"html": html}]}]},
    )
    variant = {
        "markdown": html.replace("qr.jpg", "data:image/png;base64,YQ=="),
        "pages": {1: Page(1, [block])},
        "meta": {"assets": [], "source": {"capture_sha256": "capture"}},
    }
    assert _observe_visual([case], variant)["label"]["status"] == "usable"
    variant["markdown"] = html.replace("A001018635", "A001018636")
    assert _observe_visual([case], variant)["label"]["reason"] == "final_content_attribution"


def test_merged_image_verifies_preservation_but_does_not_deliver_a_chart_table():
    left = {
        "id": "left",
        "page": 1,
        "feature": "chart",
        "bbox": [0.1, 0.1, 0.45, 0.5],
        "values": [{"category": "Yes", "series": "Count", "unit": "", "value": "1"}],
    }
    right = left | {
        "id": "right",
        "bbox": [0.5, 0.1, 0.9, 0.5],
        "values": [left["values"][0] | {"value": "2"}],
    }
    span = {"image_path": "chart.png"}
    block = Block(
        "merged",
        "image",
        bbox=[0.1, 0.1, 0.9, 0.5],
        metadata={
            "nested_blocks": [{"type": "image_body", "spans": [span]}],
        },
    )
    variant = {
        "markdown": "![](data:image/png;base64,YQ==)",
        "pages": {1: Page(1, [block])},
        "meta": {
            "assets": [{"key": "chart.png", "sha256": sha256(b"a").hexdigest()}],
            "source": {"capture_sha256": "capture"},
        },
    }
    rows = _observe_visual([left, right], variant)
    assert all(row["status"] == "missing" and row["printed"]["fn"] == 1 for row in rows.values())
    assert _observe_visual([left], variant)["left"]["status"] == "missing"

    photo = left | {"feature": "image", "sub_type": "natural_image"}
    assert _observe_visual([photo], variant)["left"]["status"] == "usable"
    photo["text_anchors"] = [{"text": "Printed"}]
    assert _observe_visual([photo], variant)["left"]["status"] == "pending"

    span["content"] = "| Category | Count |\n| --- | --- |\n| Yes | 1 |"
    variant["markdown"] += f"\n\n{span['content']}"
    assert all(
        row["status"] == "pending" for row in _observe_visual([left, right], variant).values()
    )
    right["values"][0]["category"] = "No"
    rows = _observe_visual([left, right], variant)
    assert rows["left"]["status"] == "usable"
    assert rows["left"]["block_ids"] == ["merged"]
    assert rows["right"]["reason"] == "source_attribution"
