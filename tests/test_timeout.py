"""
Per-document timeout tests.
"""

import contextlib
import io
import time
import unittest
from pathlib import Path
from unittest import IsolatedAsyncioTestCase

import xray

root_path = Path(__file__).resolve().parent / "assets"
SLOW_PDF = root_path / "bad_cross_hatched_redactions.pdf"
FAST_PDF = root_path / "rectangles_yes.pdf"


class TimeoutTest(IsolatedAsyncioTestCase):
    async def test_timeout_raises_typed_error_and_stops_work(self):
        started = time.monotonic()
        with self.assertRaises(xray.InspectionTimeoutError) as ctx:
            await xray.inspect(SLOW_PDF, timeout=0.05)
        elapsed = time.monotonic() - started
        # Stopped near the limit, not after the full scan.
        self.assertLess(elapsed, 1.0)
        self.assertEqual(ctx.exception.timeout, 0.05)
        self.assertGreaterEqual(ctx.exception.elapsed, 0.05)
        # Error carries timing only, never document content or paths.
        self.assertNotIn("cross_hatched", str(ctx.exception))

    async def test_generous_timeout_matches_no_timeout(self):
        expected = await xray.inspect(FAST_PDF)
        actual = await xray.inspect(FAST_PDF, timeout=30)
        self.assertEqual(actual, expected)
        self.assertTrue(actual)

    async def test_default_behavior_unchanged(self):
        self.assertEqual(
            await xray.inspect(FAST_PDF),
            await xray.inspect(FAST_PDF, timeout=None),
        )

    async def test_invalid_timeout_rejected(self):
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                await xray.inspect(FAST_PDF, timeout=bad)

    async def test_cli_timeout_exits_nonzero(self):
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as ctx,
        ):
            await xray.cli([str(SLOW_PDF), "--timeout", "0.05"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("timed out", stderr.getvalue())

    async def test_cli_without_timeout_still_works(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            await xray.cli([str(FAST_PDF)])
        self.assertIn("bbox", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
