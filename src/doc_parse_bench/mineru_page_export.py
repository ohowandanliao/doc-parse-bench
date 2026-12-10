"""Prepare MinerU 3.x source-page tables for OmniDocBench."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from .io import read_json, safe_name, sha256, write_json
from .mineru_middle import _type_name, extract_pdf_info
from .provenance import check_gt_coverage, page_projection_manifest

# Filter arguments, corresponding keys from older replay configs, and their defaults.
_REPLAY_OPTIONS = {
    "keep_header_footer_enabled": ("keep_header_footer", False),
    "remove_toc": ("keep_toc", True),
    "remove_appendix": ("keep_appendix", False),
    "seal_enabled": ("seal_rec", False),
    "chart_analysis_enabled": ("chart_analysis", False),
    "image_analysis_enabled": ("image_analysis", False),
    "relevel_titles_enabled": ("relevel_titles", True),
    "title_rules_enabled": ("title_rules", False),
}


def _filter_options(config: dict) -> dict[str, bool]:
    if not isinstance(config, dict):
        raise ValueError("PDF2Text 回放配置必须是 JSON 对象")
    config = config.copy()
    if config.pop("replay_api", "apply_filters") != "apply_filters":
        raise ValueError("逐页回放只支持 replay_api=apply_filters")
    if config.pop("structure_repair", False) is not False:
        raise ValueError("逐页回放要求 structure_repair=false")
    if any(type(value) is not bool for value in config.values()):
        raise ValueError("PDF2Text 过滤开关必须是布尔值")
    if config.keys() == _REPLAY_OPTIONS.keys():
        return config
    legacy_keys = {key for key, _ in _REPLAY_OPTIONS.values()}
    if not config.keys() <= legacy_keys:
        raise ValueError("请提供完整的八个 apply_filters 开关，或使用原有 PDF2Text 配置字段")
    options = {}
    for flag, (key, default) in _REPLAY_OPTIONS.items():
        value = config.get(key, default)
        options[flag] = not value if flag.startswith("remove_") else value
    return options


def project_source_tables(pdf_info: list[dict]) -> tuple[list[dict], list[dict]]:
    """Restore native pre-merge table blocks to their original page and position."""
    projected, restored = [], []
    seen_pages = set()
    for page in pdf_info:
        page_idx = page.get("page_idx")
        if type(page_idx) is not int or page_idx < 0 or page_idx in seen_pages:
            raise ValueError(f"MinerU 原始页码无效或重复：{page_idx!r}")
        seen_pages.add(page_idx)
        blocks = page["para_blocks"]
        sources = [
            block
            for block in page.get("preproc_blocks", [])
            if _type_name(block["type"]) == "table"
        ]
        matched = set()
        page_blocks = list(blocks)
        for position, block in enumerate(blocks):
            if _type_name(block["type"]) != "table":
                continue
            index, bbox = block.get("index"), block.get("bbox")
            matches = [
                source_position
                for source_position, source in enumerate(sources)
                if index is not None
                and bbox
                and (source.get("index"), source.get("bbox")) == (index, bbox)
            ]
            if len(matches) != 1 or matches[0] in matched:
                raise ValueError(f"第 {page_idx + 1} 页表格 index={index} 缺少唯一的合并前片段")
            source_position = matches[0]
            matched.add(source_position)
            source = sources[source_position]
            source_blocks = source.get("blocks") or []
            if any(child.get("lines_deleted") for child in source_blocks):
                raise ValueError(f"第 {page_idx + 1} 页表格 index={index} 的合并前片段已被清除")
            if not any(
                _type_name(child["type"]) == "table_body"
                and _type_name(span.get("type")) == "table"
                and (span.get("html") or span.get("image_path"))
                for child in source_blocks
                for line in child.get("lines", [])
                for span in line.get("spans", [])
            ):
                raise ValueError(f"第 {page_idx + 1} 页表格 index={index} 的合并前片段缺少表格正文")
            if source == block:
                continue
            table = source.copy()
            table["blocks"] = [
                child
                for child in source["blocks"]
                if not (
                    _type_name(child["type"]) == "table_caption"
                    and {**child, "type": "text"} in blocks
                )
            ]
            page_blocks[position] = table
            restored.append({"page": page_idx + 1, "native_index": index})
        if len(matched) != len(sources):
            raise ValueError(f"第 {page_idx + 1} 页存在缺少渲染位置的合并前表格片段")
        projected.append({**page, "para_blocks": page_blocks})
    return deepcopy(projected), restored


def _render_predictions(
    files: list[Path], output: Path, options: dict[str, bool] | None, include_documents: bool
) -> dict:
    if options is None:
        from mineru.backend.vlm import vlm_middle_json_mkcontent
        from mineru.utils.enum_class import MakeMode

        def render(pages):
            # Native union_make normalizes spans in place.
            return vlm_middle_json_mkcontent.union_make(deepcopy(pages), MakeMode.MM_MD)

        rendering = {
            "render_mode": "mineru-native",
            "mineru_renderer_sha256": sha256(Path(vlm_middle_json_mkcontent.__file__)),
        }
    else:
        from pdf2text.core.parse import mineru_client, mineru_filters

        render = mineru_client.render_mineru_markdown
        rendering = {
            "render_mode": "p2t-apply-filters",
            "pdf2text_replay_api": "apply_filters",
            "pdf2text_config": options,
            "pdf2text_source_sha256": {
                module.__name__: sha256(Path(module.__file__))
                for module in (mineru_client, mineru_filters)
            },
        }

    directory = output / "OmniDocBench"
    directory.mkdir(parents=True)
    full_directory = output / "MPDocBench"
    if include_documents:
        full_directory.mkdir()
    documents = {}
    for path in files:
        name = safe_name(path.stem.removesuffix(".middle_json"))
        if name in documents:
            raise ValueError(f"重复的 MinerU 文档输出：{name}")
        try:
            response = read_json(path)
            if isinstance(response, list):
                pdf_info = response
            elif isinstance(response, dict) and "pdf_info" in response:
                pdf_info = response["pdf_info"]
            else:
                pdf_info = extract_pdf_info(response)
            if not isinstance(pdf_info, list) or not pdf_info:
                raise ValueError("pdf_info 必须是非空的原始页列表")
            for page in pdf_info:
                if not isinstance(page, dict) or not all(
                    isinstance(page.get(key), list) for key in ("preproc_blocks", "para_blocks")
                ):
                    raise ValueError("原始页必须包含 preproc_blocks 和 para_blocks")
            projected, restored = project_source_tables(pdf_info)
            indices = [page["page_idx"] for page in pdf_info]
            if indices != sorted(indices):
                raise ValueError("MinerU 原始页码必须按顺序排列")
        except (KeyError, ValueError) as error:
            raise ValueError(f"{path.name}：{error}") from error
        filename = f"{name}.pdf"
        if options is not None:
            mineru_filters.apply_filters(projected, filename=filename, **options)
        for page in projected:
            number = page["page_idx"] + 1
            (directory / f"{name}__p{number:04d}.md").write_text(render([page]), encoding="utf-8")
        if include_documents:
            # Optional legacy document export retains the native document view.
            full_pages = pdf_info if restored else projected
            if restored and options is not None:
                mineru_filters.apply_filters(full_pages, filename=filename, **options)
            (full_directory / f"{name}.md").write_text(render(full_pages), encoding="utf-8")
        documents[name] = {
            "source_sha256": sha256(path),
            "pages": len(projected),
            "restored_tables": restored,
        }
    return {"kind": "prediction", **rendering, "documents": documents}


def export_mineru_predictions(
    raw: Path,
    config: Path | None,
    output: Path,
    *,
    gt: Path | None = None,
    include_documents: bool = False,
    allow_missing: bool = False,
) -> dict:
    """Export original pages, using native MinerU rendering when config is None."""
    if allow_missing and gt is None:
        raise ValueError("--allow-missing 需要同时提供 --gt")
    files = (
        [raw]
        if raw.is_file()
        else sorted(path for path in raw.glob("*.json") if path.stem != "manifest")
    )
    if not files:
        raise ValueError(
            f"没有 MinerU 原始响应：{raw}。请保留同批推理中含 preproc_blocks 的 middle_json"
        )
    options = _filter_options(read_json(config)) if config is not None else None
    output = output.resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError(f"输出目录非空，请选用新目录：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / "export"
        try:
            manifest = _render_predictions(files, staged, options, include_documents)
        except ImportError as error:
            environment = "MinerU 原生" if config is None else "PDF2Text"
            raise ValueError(f"请在原评测的 {environment} 渲染环境中执行导出（{error}）") from error
        if gt is not None:
            manifest["gt_coverage"] = check_gt_coverage(
                staged, gt, include_documents=include_documents, allow_missing=allow_missing
            )
        manifest.update(page_projection_manifest(staged, "MinerU 3.x preproc_blocks"))
        write_json(staged / "manifest.json", manifest)
        staged.rename(output)
    return {
        "output": str(output),
        "documents": len(manifest["documents"]),
        "pages": sum(item["pages"] for item in manifest["documents"].values()),
        "restored_tables": sum(
            len(item["restored_tables"]) for item in manifest["documents"].values()
        ),
    }
