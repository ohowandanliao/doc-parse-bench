from copy import deepcopy

import pytest

from doc_parse_bench import mineru_page_export
from doc_parse_bench.io import read_json, sha256, write_json
from doc_parse_bench.mineru_page_export import project_source_tables
from doc_parse_bench.provenance import verify_page_predictions


def _table(html, *annotations):
    return {
        "type": "table",
        "index": 0,
        "bbox": [10, 10, 100, 100],
        "blocks": [
            {
                "type": "table_body",
                "lines": [{"spans": [{"type": "table", "html": html}]}],
            },
            *annotations,
        ],
    }


def test_project_source_tables_restores_both_pages_independently():
    note = {"type": "table_footnote", "lines": [{"spans": [{"content": "note"}]}]}
    caption = {"type": "table_caption", "lines": [{"spans": [{"content": "caption"}]}]}
    caption_as_text = {**caption, "type": "text"}
    first = _table('<table><tr><td rowspan="2">a</td></tr></table>')
    second = _table("<table><tr><td>b</td></tr></table>", caption, note)
    merged = _table("<table><tr><td>a</td></tr><tr><td>b</td></tr></table>", note)
    placeholder = _table("")
    placeholder["blocks"][0].update(lines=[], lines_deleted=True)
    heading = {"type": "title", "level": 2}
    pdf_info = [
        {"page_idx": 0, "preproc_blocks": [first], "para_blocks": [heading, merged]},
        {
            "page_idx": 1,
            "preproc_blocks": [second],
            "para_blocks": [placeholder, caption_as_text],
        },
        {"page_idx": 2, "para_blocks": []},
    ]
    original = deepcopy(pdf_info)

    projected, restored = project_source_tables(pdf_info)

    assert restored == [{"page": 1, "native_index": 0}, {"page": 2, "native_index": 0}]
    assert projected[0]["para_blocks"] == [heading, first]
    assert projected[1]["para_blocks"] == [
        _table("<table><tr><td>b</td></tr></table>", note),
        caption_as_text,
    ]
    assert projected[2] == pdf_info[2]
    projected[0]["para_blocks"][1]["blocks"].clear()
    assert pdf_info == original


@pytest.mark.parametrize("source_count", [0, 2])
def test_project_source_tables_rejects_missing_or_ambiguous_fragments(source_count):
    table = _table("<table><tr><td>a</td></tr></table>")
    with pytest.raises(ValueError, match="第 1 页表格 index=0 缺少唯一的合并前片段"):
        project_source_tables(
            [{"page_idx": 0, "preproc_blocks": [table] * source_count, "para_blocks": [table]}]
        )


@pytest.mark.parametrize(
    "pages, documents, allow_missing, error",
    [
        ((1, 2), ("doc",), False, None),
        ((1,), ("doc",), False, r"OmniDocBench.*缺少 1 项.*doc__p0002"),
        ((1, 3), ("doc",), True, r"OmniDocBench.*多出 1 项.*doc__p0003"),
        ((1, 2), ("other",), True, r"MPDocBench.*多出 1 项.*other"),
        ((1,), ("doc",), True, None),
    ],
)
def test_export_checks_page_and_document_ids_before_publishing(
    tmp_path, monkeypatch, pages, documents, allow_missing, error
):
    gt = tmp_path / "gt"
    omni_gt = gt / "OmniDocBench/gt.json"
    write_json(
        omni_gt,
        [{"page_info": {"image_path": f"doc__p{number:04d}.jpg"}} for number in (1, 2)],
    )
    write_json(gt / "MPDocBench/gt.json", [{"page_info": {"image_path": "doc.pdf"}}])
    raw = tmp_path / "doc.json"
    config = tmp_path / "p2t.json"
    output = tmp_path / "predictions"
    write_json(raw, {})
    write_json(config, {})

    async def render(files, staged, settings, include_documents):
        assert files == [raw] and settings == {} and include_documents
        for backend, names in (
            ("OmniDocBench", [f"doc__p{number:04d}" for number in pages]),
            ("MPDocBench", documents),
        ):
            directory = staged / backend
            directory.mkdir(parents=True)
            for name in names:
                (directory / f"{name}.md").write_text("", encoding="utf-8")
        return {
            "kind": "prediction",
            "documents": {"doc": {"pages": len(pages), "restored_tables": []}},
        }

    def export():
        return mineru_page_export.export_mineru_predictions(
            raw, config, output, gt=gt, include_documents=True, allow_missing=allow_missing
        )

    monkeypatch.setattr(mineru_page_export, "_render_predictions", render)
    if error:
        with pytest.raises(ValueError, match=error):
            export()
        assert not output.exists()
        return

    assert export()["pages"] == len(pages)
    coverage = read_json(output / "manifest.json")["gt_coverage"]
    assert coverage["OmniDocBench"] == {
        "gt_sha256": sha256(omni_gt),
        "expected": 2,
        "provided": len(pages),
        "missing": ["doc__p0002.md"] if len(pages) == 1 else [],
    }
    assert coverage["MPDocBench"]["provided"] == 1
    verify_page_predictions(output, gt, allow_missing=allow_missing)
    expected_samples = read_json(omni_gt)
    expected_samples[0]["layout_dets"] = []
    write_json(omni_gt, expected_samples)
    with pytest.raises(ValueError, match="对账记录与本次 GT 不一致"):
        verify_page_predictions(output, gt, allow_missing=allow_missing)
