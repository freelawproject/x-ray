"""Differential evaluation report for x-ray pull requests.

Runs ``xray.inspect()`` over every PDF in a corpus under two
checkouts (base and head), in separate subprocesses so the two
versions never share an interpreter, then diffs the normalized
findings. The report shows, per file, which findings a change adds,
removes, or alters, plus finding counts by type and runtime
statistics. It is report-only: differences never fail the run.

Finding text is never emitted raw. Reports carry only a hash of the
normalized text and a masked preview with no digits, so CI artifacts
cannot leak the personal information x-ray exists to find.

Usage:
    python tools/evaluation.py \
        --base-dir <base checkout> \
        --head-dir <head checkout> \
        --corpus <directory of PDFs> \
        --out <output directory>
"""

import argparse
import asyncio
import hashlib
import inspect as _inspect
import json
import os
import re
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, cast

HERE = Path(__file__).resolve().parent


def mask(text: str) -> str:
    """Mask finding text for reports; never emit digits."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= 4:
        return "*" * len(text)
    head = text[:2] if text[:2].isalpha() else "**"
    tail = text[-1] if text[-1].isalpha() else "*"
    return f"{head}***{tail}"


def normalize(result: dict[Any, Any]) -> list[dict[str, Any]]:
    """Normalize an inspect() result into comparable findings."""
    findings = []
    for page, items in sorted(result.items(), key=lambda kv: int(kv[0])):
        for item in items:
            text = re.sub(r"\s+", " ", str(item.get("text", ""))).strip()
            bbox = [round(float(v), 1) for v in item.get("bbox", [])]
            findings.append(
                {
                    "page": int(page),
                    "bbox": bbox,
                    "type": str(
                        getattr(item.get("type"), "value", None)
                        or item.get("type", "TEXT_UNDER_RECTANGLE")
                    ),
                    "text_sha256": hashlib.sha256(text.encode()).hexdigest()[
                        :16
                    ],
                    "text_masked": mask(text),
                }
            )
    findings.sort(key=lambda f: (f["page"], f["bbox"], f["text_sha256"]))
    return findings


def run_corpus(corpus: Path) -> list[dict[str, Any]]:
    """Inspect every PDF in the corpus; isolate per-file errors."""
    import xray  # Resolved from the checkout on PYTHONPATH.

    rows = []
    for pdf in sorted(corpus.glob("*.pdf")):
        start = time.perf_counter()
        row: dict[str, Any] = {
            "file": pdf.name,
            "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        }
        try:
            result = xray.inspect(pdf)
            if _inspect.iscoroutine(result):
                result = asyncio.run(result)
            row["findings"] = normalize(cast("dict[Any, Any]", result or {}))
            row["error"] = None
        except Exception as exc:  # One bad file must not abort.
            row["findings"] = cast("list[dict[str, Any]]", [])
            row["error"] = f"{type(exc).__name__}: {exc}"
        row["seconds"] = round(time.perf_counter() - start, 4)
        rows.append(row)
    return rows


def run_side(
    label: str,
    checkout: Path,
    corpus: Path,
    python: str,
    out: Path,
) -> list[dict[str, Any]]:
    """Run the corpus under one checkout in a subprocess."""
    dest = out / f"{label}.json"
    env = {**os.environ, "PYTHONPATH": str(checkout)}
    proc = subprocess.run(
        [
            python,
            str(HERE / "evaluation.py"),
            "--runner",
            "--corpus",
            str(corpus),
            "--out",
            str(dest),
        ],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    print(f"[{label}] {proc.stdout.strip()}")
    if proc.returncode != 0:
        print(proc.stderr[-2000:], file=sys.stderr)
        raise SystemExit(f"runner failed for {label}")
    return json.loads(dest.read_text())


def identity(finding: dict[str, Any]) -> tuple[Any, ...]:
    """Return the identity key for a finding."""
    return (
        finding["page"],
        tuple(finding["bbox"]),
        finding["text_sha256"],
    )


def bbox_key(finding: dict[str, Any]) -> tuple[Any, ...]:
    """Return the page-and-box key for a finding."""
    return (finding["page"], tuple(finding["bbox"]))


def diff_rows(
    base_rows: list[dict[str, Any]], head_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Per-file added/removed/text-changed findings."""
    base = {r["file"]: r for r in base_rows}
    head = {r["file"]: r for r in head_rows}
    per_file = []
    for name in sorted(set(base) | set(head)):
        b = {identity(f): f for f in base.get(name, {}).get("findings", [])}
        h = {identity(f): f for f in head.get(name, {}).get("findings", [])}
        added = [h[k] for k in h.keys() - b.keys()]
        removed = [b[k] for k in b.keys() - h.keys()]
        # Same box, different text: the finding changed, it was
        # not simply added and removed.
        removed_boxes = {bbox_key(f): f for f in removed}
        changed = []
        for finding in list(added):
            old = removed_boxes.get(bbox_key(finding))
            if old:
                changed.append(
                    {
                        "bbox": finding["bbox"],
                        "page": finding["page"],
                        "before": old["text_masked"],
                        "after": finding["text_masked"],
                    }
                )
                added.remove(finding)
                removed.remove(old)
        if added or removed or changed:
            per_file.append(
                {
                    "file": name,
                    "added": added,
                    "removed": removed,
                    "changed": changed,
                }
            )
    return per_file


def runtime_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize per-file runtimes."""
    secs = sorted(r["seconds"] for r in rows)
    if not secs:
        return {"total_s": 0, "p50_s": 0, "p95_s": 0, "max_s": 0}
    return {
        "total_s": round(sum(secs), 3),
        "p50_s": round(statistics.median(secs), 4),
        "p95_s": round(secs[int(0.95 * (len(secs) - 1))], 4),
        "max_s": secs[-1],
        "slowest": max(rows, key=lambda r: r["seconds"])["file"],
    }


def summarize(
    base_rows: list[dict[str, Any]],
    head_rows: list[dict[str, Any]],
    per_file: list[dict[str, Any]],
    base_label: str,
    head_label: str,
) -> dict[str, Any]:
    """Build the summary metrics for the report."""
    return {
        "base_label": base_label,
        "head_label": head_label,
        "files": len(head_rows),
        "base_findings": sum(len(r["findings"]) for r in base_rows),
        "head_findings": sum(len(r["findings"]) for r in head_rows),
        "base_errors": [r["file"] for r in base_rows if r["error"]],
        "head_errors": [r["file"] for r in head_rows if r["error"]],
        "files_changed": len(per_file),
        "added": sum(len(d["added"]) for d in per_file),
        "removed": sum(len(d["removed"]) for d in per_file),
        "changed_text_same_bbox": sum(len(d["changed"]) for d in per_file),
        "base_types": dict(
            Counter(f["type"] for r in base_rows for f in r["findings"])
        ),
        "head_types": dict(
            Counter(f["type"] for r in head_rows for f in r["findings"])
        ),
        "base_runtime": runtime_stats(base_rows),
        "head_runtime": runtime_stats(head_rows),
    }


def render_markdown(
    summary: dict[str, Any], per_file: list[dict[str, Any]]
) -> str:
    """Render the report as Markdown."""
    lines = [
        "# x-ray evaluation diff: "
        f"{summary['base_label']} -> {summary['head_label']}",
        "",
        "| Metric | Base | Head |",
        "|---|---|---|",
        f"| Corpus PDFs | {summary['files']} | {summary['files']} |",
        f"| Findings | {summary['base_findings']} | "
        f"{summary['head_findings']} |",
        f"| Errors | {len(summary['base_errors'])} | "
        f"{len(summary['head_errors'])} |",
        f"| Runtime total (s) | "
        f"{summary['base_runtime']['total_s']} | "
        f"{summary['head_runtime']['total_s']} |",
        f"| Runtime p50 (s) | "
        f"{summary['base_runtime']['p50_s']} | "
        f"{summary['head_runtime']['p50_s']} |",
        f"| Runtime p95 (s) | "
        f"{summary['base_runtime']['p95_s']} | "
        f"{summary['head_runtime']['p95_s']} |",
        "",
        f"Added: {summary['added']} · "
        f"Removed: {summary['removed']} · "
        "Text changed (same box): "
        f"{summary['changed_text_same_bbox']} · "
        f"Files changed: {summary['files_changed']}",
        "",
        "Finding text is masked; previews contain no raw text or digits.",
        "",
        "## Changed files",
        "",
    ]
    if not per_file:
        lines.append("No finding changes.")
    for entry in per_file:
        lines.append(f"### {entry['file']}")
        lines.extend(
            f"- ADD p{f['page']} {f['type']} {f['bbox']} {f['text_masked']}"
            for f in entry["added"]
        )
        lines.extend(
            f"- DEL p{f['page']} {f['type']} {f['bbox']} {f['text_masked']}"
            for f in entry["removed"]
        )
        lines.extend(
            f"- CHG p{c['page']} {c['bbox']} {c['before']} -> {c['after']}"
            for c in entry["changed"]
        )
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    """Run the differential evaluation from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runner", action="store_true", help=argparse.SUPPRESS
    )
    parser.add_argument("--base-dir")
    parser.add_argument("--head-dir")
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--out", required=True)
    parser.add_argument("--base-label", default="base")
    parser.add_argument("--head-label", default="head")
    args = parser.parse_args()

    corpus = Path(args.corpus).resolve()

    if args.runner:
        rows = run_corpus(corpus)
        Path(args.out).write_text(json.dumps(rows, indent=2))
        errors = sum(1 for r in rows if r["error"])
        total = sum(len(r["findings"]) for r in rows)
        print(f"{len(rows)} files, {total} findings, {errors} errors")
        return 0

    if not args.base_dir or not args.head_dir:
        parser.error("--base-dir and --head-dir are required")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    base_rows = run_side(
        "base",
        Path(args.base_dir).expanduser().resolve(),
        corpus,
        args.python,
        out,
    )
    head_rows = run_side(
        "head",
        Path(args.head_dir).expanduser().resolve(),
        corpus,
        args.python,
        out,
    )
    per_file = diff_rows(base_rows, head_rows)
    summary = summarize(
        base_rows,
        head_rows,
        per_file,
        args.base_label,
        args.head_label,
    )
    (out / "diff.json").write_text(
        json.dumps({"summary": summary, "per_file": per_file}, indent=2)
    )
    (out / "diff.md").write_text(render_markdown(summary, per_file))
    print(json.dumps(summary, indent=2))
    # Report-only: differences never fail the run.
    return 0


if __name__ == "__main__":
    sys.exit(main())
