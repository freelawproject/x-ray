"""Tests for the differential evaluation report tool."""

import importlib.util
import unittest
from pathlib import Path
from typing import Any

_spec = importlib.util.spec_from_file_location(
    "evaluation",
    Path(__file__).resolve().parent.parent / "tools" / "evaluation.py",
)
assert _spec is not None and _spec.loader is not None
evaluation = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evaluation)


def finding(
    page: int = 1,
    bbox: tuple[float, ...] = (0.0, 0.0, 10.0, 10.0),
    text: str = "secret",
) -> dict[str, Any]:
    """Build one normalized finding."""
    return evaluation.normalize({page: [{"bbox": list(bbox), "text": text}]})[
        0
    ]


def row(
    name: str,
    findings: list[dict[str, Any]],
    seconds: float = 0.1,
    error: str | None = None,
) -> dict[str, Any]:
    """Build one corpus result row."""
    return {
        "file": name,
        "findings": findings,
        "seconds": seconds,
        "error": error,
    }


class MaskTest(unittest.TestCase):
    """Tests for MaskTest."""

    def test_mask_never_emits_digits(self):
        """Test mask never emits digits."""
        masked = evaluation.mask("123-45-6789")
        self.assertFalse(any(c.isdigit() for c in masked))

    def test_mask_short_text(self):
        """Test mask short text."""
        self.assertEqual(evaluation.mask("ab"), "**")

    def test_mask_long_text(self):
        """Test mask long text."""
        self.assertEqual(evaluation.mask("hello world"), "he***d")


class NormalizeTest(unittest.TestCase):
    """Tests for NormalizeTest."""

    def test_normalize_hashes_and_masks_text(self):
        """Test normalize hashes and masks text."""
        result = finding(text="123-45-6789")
        self.assertNotIn("123", result["text_masked"])
        self.assertEqual(len(result["text_sha256"]), 16)
        self.assertEqual(result["page"], 1)

    def test_normalize_empty_result(self):
        """Test normalize empty result."""
        self.assertEqual(evaluation.normalize({}), [])


class DiffTest(unittest.TestCase):
    """Tests for DiffTest."""

    def test_identical_rows_have_no_diff(self):
        """Test identical rows have no diff."""
        rows = [row("a.pdf", [finding()])]
        self.assertEqual(evaluation.diff_rows(rows, rows), [])

    def test_added_and_removed_findings(self):
        """Test added and removed findings."""
        base = [row("a.pdf", [finding(text="before")])]
        head = [
            row(
                "a.pdf",
                [finding(bbox=(20.0, 0.0, 30.0, 10.0), text="after")],
            )
        ]
        diff = evaluation.diff_rows(base, head)
        self.assertEqual(len(diff), 1)
        self.assertEqual(len(diff[0]["added"]), 1)
        self.assertEqual(len(diff[0]["removed"]), 1)
        self.assertEqual(diff[0]["changed"], [])

    def test_same_box_new_text_is_changed(self):
        """Test same box new text is changed."""
        base = [row("a.pdf", [finding(text="before")])]
        head = [row("a.pdf", [finding(text="afterwards")])]
        diff = evaluation.diff_rows(base, head)
        self.assertEqual(len(diff[0]["changed"]), 1)
        self.assertEqual(diff[0]["added"], [])
        self.assertEqual(diff[0]["removed"], [])

    def test_file_only_on_one_side(self):
        """Test file only on one side."""
        diff = evaluation.diff_rows([], [row("new.pdf", [finding()])])
        self.assertEqual(diff[0]["file"], "new.pdf")
        self.assertEqual(len(diff[0]["added"]), 1)


class SummaryTest(unittest.TestCase):
    """Tests for SummaryTest."""

    def test_summary_counts_and_errors(self):
        """Test summary counts and errors."""
        base = [row("a.pdf", [finding()], error="Boom: x")]
        head = [row("a.pdf", [finding(), finding(text="more")])]
        per_file = evaluation.diff_rows(base, head)
        summary = evaluation.summarize(base, head, per_file, "base", "head")
        self.assertEqual(summary["base_findings"], 1)
        self.assertEqual(summary["head_findings"], 2)
        self.assertEqual(summary["base_errors"], ["a.pdf"])
        self.assertEqual(summary["head_errors"], [])

    def test_runtime_stats_empty(self):
        """Test runtime stats empty."""
        stats = evaluation.runtime_stats([])
        self.assertEqual(stats["total_s"], 0)

    def test_markdown_report_masks_text(self):
        """Test markdown report masks text."""
        base = [row("a.pdf", [])]
        head = [row("a.pdf", [finding(text="123-45-6789")])]
        per_file = evaluation.diff_rows(base, head)
        summary = evaluation.summarize(base, head, per_file, "base", "head")
        report = evaluation.render_markdown(summary, per_file)
        self.assertNotIn("123-45-6789", report)
        self.assertIn("ADD", report)


if __name__ == "__main__":
    unittest.main()
