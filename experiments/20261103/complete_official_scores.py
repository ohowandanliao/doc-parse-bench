"""Complete the 30 current reports using saved official formula matches.

Usage: .venv/bin/python experiments/20261103/complete_official_scores.py
Completed formula cases are reused when resuming the same run.
"""

import argparse
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from summarize_results import BUNDLE, OUTPUT, PROJECT, build_results, collect

from doc_parse_bench.io import read_json, sha256, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output", type=Path, default=PROJECT / "artifacts/runs/official-scores-20261106"
    )
    parser.add_argument("--jobs", type=int, default=2, help="Formula workers per backend")
    parser.add_argument("--backend", choices=("OmniDocBench", "MPDocBench"))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    rows, _catalog = collect()
    selected = [
        r for r in rows if r["dataset_documents"] == 81 and r["preprocessing_profile"] == "standard"
    ]
    if len(selected) != 30:
        raise ValueError("Expected 30 current reports")
    environment = dict(os.environ)
    tex_root = PROJECT / ".cache/cdm-env/texlive"
    tex_bin = tex_root / "bin/universal-darwin"
    environment.update(
        {
            "PATH": str(tex_bin) + os.pathsep + environment["PATH"],
            "CDM_TEXLIVE_ROOT": str(tex_root),
            "MPLCONFIGDIR": str(output / "cache/matplotlib"),
            "TOKENIZERS_PARALLELISM": "false",
        }
    )
    backends = [args.backend] if args.backend else ["OmniDocBench", "MPDocBench"]

    def run_backend(backend):
        tasks = output / f"tasks-{backend}.json"
        write_json(tasks, [r for r in selected if r["backend"] == backend])
        destination = output / backend
        destination.mkdir(exist_ok=True)
        with (destination / "evaluation.log").open("w") as log:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "doc_parse_bench.backends.cdm_completion",
                    "--backend",
                    backend,
                    "--tasks",
                    str(tasks),
                    "--output",
                    str(destination),
                    "--jobs",
                    str(args.jobs),
                ],
                cwd=PROJECT,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        if result.returncode:
            raise RuntimeError(f"{backend} CDM failed; see {destination / 'evaluation.log'}")
        print(f"Completed {backend}", flush=True)

    with ThreadPoolExecutor(max_workers=len(backends)) as pool:
        list(pool.map(run_backend, backends))
    completed = []
    for backend in ("OmniDocBench", "MPDocBench"):
        path = output / backend / "completed.json"
        if not path.is_file():
            print(f"Only {args.backend} completed; run the remaining backend before publishing.")
            return
        completed.extend(read_json(path))
    if len(completed) != 30:
        raise ValueError("Expected 30 completed reports")
    manifest = output / "completion.json"
    write_json(
        manifest,
        {
            "source_inventory_sha256": sha256(BUNDLE / "combined/sources.json"),
            "reports": completed,
            "inference_calls": 0,
            "matching_reruns": 0,
        },
    )
    write_json(
        OUTPUT / "official-completion.json",
        {
            "manifest": str(manifest.relative_to(PROJECT)),
            "manifest_sha256": sha256(manifest),
        },
    )
    build_results()
    print(PROJECT / "docs/评测结果汇总.md", flush=True)


if __name__ == "__main__":
    main()
