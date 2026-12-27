"""
Find bad redactions.
"""

import argparse
import json
import multiprocessing
import sys
import time
from pathlib import Path
from queue import Empty

import httpx2
from fitz import Document

from .custom_types import PdfRedactionsDict
from .pdf_utils import get_bad_redactions
from .text_utils import check_if_all_dates


class InspectionTimeoutError(TimeoutError):
    """Raised when inspecting a document exceeds its time limit.

    Carries only timing information, never document content, so it is
    safe to log or return to callers.
    """

    def __init__(self, timeout: float, elapsed: float) -> None:
        self.timeout = timeout
        self.elapsed = elapsed
        super().__init__(
            f"Inspection timed out after {elapsed:.3f}s (limit {timeout:.3f}s)"
        )


def _inspect_sync(file: str | bytes | Path) -> PdfRedactionsDict:
    """Run the synchronous PDF analysis for one document."""
    if isinstance(file, bytes):
        pdf = Document(stream=file, filetype="pdf")
    else:
        # str filepath or Pathlib Path
        pdf = Document(file)

    with pdf:
        bad_redactions = {}
        for page_number, page in enumerate(pdf, start=1):
            redactions = get_bad_redactions(page)
            if redactions:
                bad_redactions[page_number] = redactions

    return check_if_all_dates(bad_redactions)


def _inspect_worker(
    file: str | bytes | Path,
    results: "multiprocessing.Queue",
) -> None:
    """Worker-process entry point; reports result or error by queue."""
    try:
        results.put(("ok", _inspect_sync(file)))
    except BaseException as exc:  # noqa: BLE001 - forwarded to parent
        try:
            results.put(("error", exc))
        except Exception:
            results.put(("error", RuntimeError(type(exc).__name__)))


def _inspect_with_timeout(
    file: str | bytes | Path,
    timeout: float,
    started: float,
) -> PdfRedactionsDict:
    """Inspect in a worker process that is terminated at the limit.

    Analysis is CPU-bound synchronous work, so an asyncio timeout
    alone cannot stop it. A worker process can be terminated, which
    gives callers a real bound on per-document time.
    """
    context = multiprocessing.get_context()
    results = context.Queue()
    worker = context.Process(
        target=_inspect_worker, args=(file, results), daemon=True
    )
    worker.start()
    remaining = timeout - (time.monotonic() - started)
    try:
        status, payload = results.get(timeout=max(remaining, 0))
    except Empty:
        worker.terminate()
        worker.join()
        raise InspectionTimeoutError(
            timeout, time.monotonic() - started
        ) from None
    worker.join()
    if status == "error":
        raise payload
    return payload


async def inspect(
    file: str | bytes | Path,
    timeout: float | None = None,
) -> PdfRedactionsDict:
    """
    Inspect a file for bad redactions and return a Dict with their info

    URL downloads are asynchronous; PDF analysis runs synchronously.

    :file: The PDF to process, as bytes if you have the file in memory (useful
    if it's coming from the network), as a unicode string if you know the
    path to the file on your local disk, or as a pathlib.Path object.
    :timeout: Optional per-document limit in seconds, covering download
    and analysis. When set, analysis runs in a worker process that is
    terminated at the limit and InspectionTimeoutError is raised;
    partial findings are never returned. The default, None, preserves
    the previous unbounded behavior exactly.
    :return: A dict with the bad redaction information. If no bad redactions
    are found, returns an empty dict.
    """
    if timeout is not None and timeout <= 0:
        raise ValueError("timeout must be greater than zero")
    started = time.monotonic()

    if isinstance(file, str) and file.startswith("https://"):
        download_timeout = 10.0
        if timeout is not None:
            download_timeout = min(download_timeout, timeout)
        async with httpx2.AsyncClient(
            http2=True, follow_redirects=True, timeout=download_timeout
        ) as client:
            response = await client.get(file)
            response.raise_for_status()
            file = response.content

    if timeout is None:
        return _inspect_sync(file)
    return _inspect_with_timeout(file, timeout, started)


async def cli(args=None):
    """Process command line arguments."""
    parser = argparse.ArgumentParser(
        prog="xray", description="Find bad redactions in a PDF."
    )
    parser.add_argument("file", help="PDF path or https:// URL")
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="per-document time limit; exit nonzero if exceeded",
    )
    parsed = parser.parse_args(args)
    try:
        result = await inspect(parsed.file, timeout=parsed.timeout)
    except InspectionTimeoutError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2))
