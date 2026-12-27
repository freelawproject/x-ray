"""
Find text hidden in turned-off optional content groups (layers).

Text on a layer whose default visibility is off does not render, but it
stays in the file and can be extracted or copied. Page redaction checks
never see it, because text extraction follows the default layer
configuration. This module turns each off layer on in memory, diffs the
extracted text spans against the default view, and reports the spans
that only appear when the layer is on. The original configuration is
always restored.
"""

import re

from fitz import Document, Rect

from .custom_types import PdfRedactionsDict, RedactionType
from .text_utils import is_ok_words, is_repeated_chars

# set_layer_ui_config actions
_LAYER_ON = 1
_LAYER_OFF = 2


def _span_text(span: dict) -> str:
    return "".join(chr(char[0]) for char in span["chars"])


def _page_spans(pdf: Document) -> dict[int, list[dict]]:
    """Text spans per page (1-based) under the current layer config."""
    spans = {}
    for page_number, page in enumerate(pdf, start=1):
        try:
            spans[page_number] = page.get_texttrace()
        except Exception:
            # One malformed page never aborts layer inspection.
            spans[page_number] = []
    return spans


def _span_key(span: dict) -> tuple:
    return (tuple(round(v, 2) for v in span["bbox"]), _span_text(span))


def _is_reportable(text: str) -> bool:
    text = text.strip()
    if not text or not re.search(r"[\d\w]", text):
        return False
    if is_repeated_chars(text):
        return False
    # Whole-word check first: is_ok_words alone leaves a fragment of
    # words like REDACTED behind.
    cleaned = re.sub(
        r"\b(confidential|privileged|redacted|name +redacted)\b",
        "",
        text,
        flags=re.IGNORECASE,
    )
    if not re.search(r"[\d\w]", cleaned):
        return False
    return is_ok_words(text)


def _already_reported(
    page_number: int,
    bbox: tuple[float, ...],
    text: str,
    existing: PdfRedactionsDict,
) -> bool:
    """Skip hidden text already reported as a bad redaction on the page."""
    span_rect = Rect(bbox)
    for redaction in existing.get(page_number, []):
        if not abs(span_rect & Rect(redaction["bbox"])):
            continue
        reported = redaction["text"].strip()
        if reported and (reported in text or text.strip() in reported):
            return True
    return False


def get_hidden_layer_redactions(
    pdf: Document,
    existing: PdfRedactionsDict | None = None,
) -> PdfRedactionsDict:
    """Find text that only exists on turned-off layers.

    :param pdf: The PyMuPDF Document to inspect. Its layer configuration
        is restored before returning.
    :param existing: Bad redactions already found, used to avoid
        reporting the same text twice.
    :return: Findings keyed by page number, in the usual shape. The
        text is prefixed with the layer name so the source is clear.
    """
    existing = existing or {}
    try:
        configs = pdf.layer_ui_configs()
    except Exception:
        # Malformed optional-content structure: nothing reliable to say.
        return {}

    off_layers = [
        config
        for config in configs
        if config.get("type") == "checkbox" and not config.get("on")
    ]
    if not off_layers:
        return {}

    baseline = {
        page_number: {_span_key(span) for span in spans}
        for page_number, spans in _page_spans(pdf).items()
    }

    findings: PdfRedactionsDict = {}
    seen: set[tuple] = set()
    for config in off_layers:
        number = config["number"]
        try:
            pdf.set_layer_ui_config(number, action=_LAYER_ON)
            revealed = _page_spans(pdf)
        except Exception:
            continue
        finally:
            try:
                pdf.set_layer_ui_config(number, action=_LAYER_OFF)
            except Exception:
                pass

        for page_number, spans in revealed.items():
            for span in spans:
                if _span_key(span) in baseline.get(page_number, set()):
                    continue
                text = _span_text(span)
                if not _is_reportable(text):
                    continue
                bbox = tuple(span["bbox"])
                layer_name = span.get("layer") or config.get("text") or ""
                key = (page_number, tuple(round(v, 2) for v in bbox), text)
                if key in seen:
                    continue
                seen.add(key)
                if _already_reported(page_number, bbox, text, existing):
                    continue
                prefix = (
                    f'hidden layer "{layer_name}": '
                    if layer_name
                    else "hidden layer: "
                )
                finding: RedactionType = {
                    "bbox": bbox,
                    "text": prefix + text.strip(),
                }
                findings.setdefault(page_number, []).append(finding)

    return findings
