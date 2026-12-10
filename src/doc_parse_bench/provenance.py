"""Reproducible content fingerprints and conversion-code identity."""

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .io import read_json, safe_name, sha256

PAGE_PROJECTION_VERSION = "source-page-markdown-v1"


def prediction_file_hashes(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): sha256(path)
        for backend in ("OmniDocBench", "MPDocBench")
        for path in sorted((directory / backend).glob("*.md"))
        if path.is_file()
    }


def page_projection_manifest(directory: Path, source: str) -> dict:
    return {
        "page_projection_version": PAGE_PROJECTION_VERSION,
        "page_table_source": source,
        "prediction_sha256": prediction_file_hashes(directory),
    }


def check_gt_coverage(
    output: Path, gt: Path, *, include_documents: bool, allow_missing: bool
) -> dict:
    coverage = {}
    backends = ("OmniDocBench", "MPDocBench") if include_documents else ("OmniDocBench",)
    for backend in backends:
        gt_file = gt / backend / "gt.json"
        names = [Path(sample["page_info"]["image_path"]).stem for sample in read_json(gt_file)]
        expected = {f"{safe_name(name)}.md" for name in names}
        if not expected or len(expected) != len(names):
            raise ValueError(f"{backend} GT 为空或含重复的预测文件名：{gt_file}")
        actual = {path.name for path in (output / backend).glob("*.md") if path.is_file()}
        missing, extra = sorted(expected - actual), sorted(actual - expected)
        if extra or (missing and not allow_missing):
            raise ValueError(
                f"{backend} 导出结果与 GT 不匹配：缺少 {len(missing)} 项 {missing[:3]}，"
                f"多出 {len(extra)} 项 {extra[:3]}"
            )
        coverage[backend] = {
            "gt_sha256": sha256(gt_file),
            "expected": len(expected),
            "provided": len(actual),
            "missing": missing,
        }
    return coverage


def verify_page_predictions(directory: Path, gt: Path, *, allow_missing: bool) -> None:
    manifest_path = directory / "manifest.json"
    manifest = read_json(manifest_path) if manifest_path.is_file() else {}
    if (
        manifest.get("kind") != "prediction"
        or manifest.get("page_projection_version") != PAGE_PROJECTION_VERSION
        or not manifest.get("page_table_source")
    ):
        raise ValueError(f"预测缺少可验证的原页导出清单：{directory}。请用对应模型的适配器重新导出")
    if any(not (directory / backend).is_dir() for backend in ("OmniDocBench", "MPDocBench")):
        raise ValueError(f"预测目录需要 OmniDocBench 和 MPDocBench 子目录：{directory}")
    if prediction_file_hashes(directory) != manifest.get("prediction_sha256"):
        raise ValueError(f"预测文件与导出清单的 SHA256 不一致，请重新导出：{directory}")
    coverage = check_gt_coverage(directory, gt, include_documents=True, allow_missing=allow_missing)
    if "gt_coverage" in manifest and coverage != manifest["gt_coverage"]:
        raise ValueError(f"预测导出的对账记录与本次 GT 不一致，请用本次 GT 重新导出：{directory}")


def fingerprint(value) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def conversion_provenance() -> dict:
    package = Path(__file__).parent
    source = {str(p.relative_to(package)): sha256(p) for p in sorted(package.rglob("*.py"))}
    result = {
        "tool_version": __version__,
        "source_sha256": fingerprint(source),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": None,
        "git_dirty": None,
    }
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=package,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=package,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if commit.returncode == 0:
            result["git_commit"] = commit.stdout.strip()
        if status.returncode == 0:
            result["git_dirty"] = bool(status.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        pass
    return result
