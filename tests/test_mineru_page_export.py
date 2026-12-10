import json
import sys
from copy import deepcopy
from types import ModuleType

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

    def render(files, staged, options, include_documents):
        assert files == [raw] and include_documents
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


@pytest.mark.parametrize("raw_format", ["array", "middle_json", "response"])
@pytest.mark.parametrize("include_documents", [False, True])
def test_export_with_apply_filters_restores_table_on_each_source_page(
    tmp_path, monkeypatch, raw_format, include_documents
):
    first, second = _table("first"), _table("second")
    combined, placeholder = _table("first second"), _table("")
    placeholder["blocks"][0].update(lines=[], lines_deleted=True)
    pages = [
        {"page_idx": 0, "preproc_blocks": [first], "para_blocks": [combined]},
        {"page_idx": 1, "preproc_blocks": [second], "para_blocks": [placeholder]},
    ]
    heading = {"type": "title", "level": 1, "text": "Original heading"}
    pages[0]["para_blocks"].insert(0, heading)
    middle_json = {"pdf_info": pages}
    payloads = {
        "array": pages,
        "middle_json": middle_json,
        "response": {"results": {"doc": {"middle_json": json.dumps(middle_json)}}},
    }
    raw = tmp_path / "doc.json"
    config = tmp_path / "p2t.json"
    write_json(raw, payloads[raw_format])
    options = {
        "keep_header_footer_enabled": False,
        "remove_toc": False,
        "remove_appendix": False,
        "seal_enabled": False,
        "chart_analysis_enabled": False,
        "image_analysis_enabled": False,
        "relevel_titles_enabled": True,
        "title_rules_enabled": True,
    }
    if raw_format == "middle_json":
        write_json(config, {"keep_appendix": True, "title_rules": True, "structure_repair": False})
    else:
        write_json(config, {"replay_api": "apply_filters", **options})

    def render(pages):
        parts = []
        for page in pages:
            for block in page["para_blocks"]:
                if block["type"] == "title":
                    parts.append("#" * block["level"] + " " + block["text"])
                else:
                    parts.extend(
                        span["html"]
                        for child in block["blocks"]
                        for line in child["lines"]
                        for span in line["spans"]
                    )
        return "\n".join(parts)

    calls = []

    def filters(pages, *, filename, **settings):
        calls.append((filename, settings, deepcopy(pages)))
        # Model an in-place title filter to detect accidental double filtering.
        for page in pages:
            for block in page["para_blocks"]:
                if block["type"] == "title":
                    block["level"] += 1

    for name in ("pdf2text", "pdf2text.core", "pdf2text.core.parse"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    package = sys.modules["pdf2text.core.parse"]
    for name, attribute, function in (
        ("mineru_client", "render_mineru_markdown", render),
        ("mineru_filters", "apply_filters", filters),
    ):
        module = ModuleType(f"{package.__name__}.{name}")
        module.__file__ = __file__
        setattr(module, attribute, function)
        setattr(package, name, module)

    out = tmp_path / "predictions"
    original_hash = sha256(raw)
    result = mineru_page_export.export_mineru_predictions(
        raw, config, out, include_documents=include_documents
    )
    assert result["restored_tables"] == 2
    expected_pages = deepcopy(pages)
    expected_pages[0]["para_blocks"][1] = first
    expected_pages[1]["para_blocks"][0] = second
    assert calls[0] == ("doc.pdf", options, expected_pages)
    assert (out / "OmniDocBench/doc__p0001.md").read_text() == "## Original heading\nfirst"
    assert (out / "OmniDocBench/doc__p0002.md").read_text() == "second"
    if include_documents:
        assert calls[1:] == [("doc.pdf", options, pages)]
        assert (out / "MPDocBench/doc.md").read_text() == "## Original heading\nfirst second"
    else:
        assert len(calls) == 1
        assert not (out / "MPDocBench").exists()
    assert sha256(raw) == original_hash

    pages[1].pop("preproc_blocks")
    write_json(raw, middle_json)
    with pytest.raises(ValueError, match="doc.json.*preproc_blocks"):
        mineru_page_export.export_mineru_predictions(raw, config, tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()


@pytest.mark.parametrize("image_only", [False, True])
def test_project_source_tables_preserves_unmerged_table(image_only):
    table = _table("<table><tr><td>unchanged</td></tr></table>")
    if image_only:
        table["blocks"][0]["lines"][0]["spans"][0] = {"type": "table", "image_path": "table.jpg"}
    pages = [{"page_idx": 0, "preproc_blocks": [table], "para_blocks": [deepcopy(table)]}]
    original = deepcopy(pages)
    projected, restored = project_source_tables(pages)
    assert projected == original
    assert restored == []
    projected[0]["para_blocks"][0]["blocks"].clear()
    assert pages == original


@pytest.mark.parametrize(
    "damage", ["deleted", "missing_blocks", "blocks", "lines", "spans", "html", "position"]
)
def test_export_rejects_unrecoverable_source_body(tmp_path, monkeypatch, damage):
    source, merged = _table("original"), _table("merged")
    page = {"page_idx": 0, "preproc_blocks": [source], "para_blocks": [merged]}
    if damage == "deleted":
        source["blocks"][0]["lines_deleted"] = True
    elif damage == "missing_blocks":
        source.pop("blocks")
    elif damage == "blocks":
        source["blocks"] = []
    elif damage == "lines":
        source["blocks"][0]["lines"] = []
    elif damage == "spans":
        source["blocks"][0]["lines"][0]["spans"] = []
    elif damage == "html":
        source["blocks"][0]["lines"][0]["spans"][0]["html"] = ""
    else:
        page["para_blocks"] = []
    raw = tmp_path / "doc.json"
    write_json(raw, {"pdf_info": [page]})
    _mock_native_renderer(monkeypatch, lambda pages, mode: pytest.fail("must not render"))
    output = tmp_path / "invalid"
    with pytest.raises(ValueError, match="doc.json.*第 1 页.*合并前"):
        mineru_page_export.export_mineru_predictions(raw, None, output)
    assert not output.exists()


def _mock_native_renderer(monkeypatch, render):
    for name in ("mineru", "mineru.backend", "mineru.backend.vlm", "mineru.utils"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    module = ModuleType("mineru.backend.vlm.vlm_middle_json_mkcontent")
    module.__file__ = __file__
    module.union_make = render
    sys.modules["mineru.backend.vlm"].vlm_middle_json_mkcontent = module
    enum = ModuleType("mineru.utils.enum_class")
    enum.MakeMode = type("MakeMode", (), {"MM_MD": "mm_markdown"})
    monkeypatch.setitem(sys.modules, enum.__name__, enum)


@pytest.mark.parametrize("merged", [False, True])
def test_native_export_keeps_page_tables_and_original_document(tmp_path, monkeypatch, merged):
    first, second = _table("first"), _table("second")
    heading = {"type": "title", "level": 2, "text": "Original heading"}
    pages = [
        {"page_idx": 0, "preproc_blocks": [first], "para_blocks": [heading, deepcopy(first)]},
        {"page_idx": 1, "preproc_blocks": [second], "para_blocks": [deepcopy(second)]},
    ]
    if merged:
        pages[0]["para_blocks"][1] = _table("first second")
        pages[1]["para_blocks"][0]["blocks"][0].update(lines=[], lines_deleted=True)
    raw = tmp_path / "doc.json"
    write_json(raw, {"pdf_info": pages})
    original_hash = sha256(raw)

    def render(pages, mode):
        assert mode == "mm_markdown"
        parts = []
        for page in pages:
            for block in page["para_blocks"]:
                if block["type"] == "title":
                    parts.append("#" * block["level"] + " " + block["text"])
                else:
                    parts.extend(
                        span["html"]
                        for child in block["blocks"]
                        for line in child["lines"]
                        for span in line["spans"]
                    )
            # union_make may mutate input; each render must be isolated.
            page["para_blocks"].clear()
        return "\n".join(parts)

    _mock_native_renderer(monkeypatch, render)
    output = tmp_path / "native"
    result = mineru_page_export.export_mineru_predictions(raw, None, output, include_documents=True)
    assert result["restored_tables"] == (2 if merged else 0)
    assert (output / "OmniDocBench/doc__p0001.md").read_text() == "## Original heading\nfirst"
    assert (output / "OmniDocBench/doc__p0002.md").read_text() == "second"
    expected = "first second" if merged else "first\nsecond"
    assert (output / "MPDocBench/doc.md").read_text() == "## Original heading\n" + expected
    assert sha256(raw) == original_hash
