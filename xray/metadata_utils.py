"""Find sensitive patterns leaked outside page content.

Page redaction checks cannot see document metadata or embedded
files. A value redacted on every page can still sit in the title,
author, XMP packet, an attachment name, or an attachment's text.

Only high-confidence patterns are reported: formatted SSNs with
valid area/group/serial ranges, and email addresses. Phone numbers
are deliberately excluded; in legal documents they collide with
dates, case numbers, and intentionally public contact details.
Ordinary metadata (titles, authors, producers) is never flagged
on its own.
"""

import re

from fitz import Document

from .custom_types import RedactionType

# Formatted SSN only. Bare nine-digit runs are too often case or
# account numbers to report.
SSN_RE = re.compile(r"\b(\d{3})[- ](\d{2})[- ](\d{4})\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

METADATA_FIELDS = (
    "title",
    "author",
    "subject",
    "keywords",
    "creator",
    "producer",
)

# Bound attachment scanning so one huge embedded file cannot stall
# inspection. Sensitive patterns near the start are still found.
MAX_ATTACHMENT_SCAN_BYTES = 1_000_000


def _valid_ssn(area: str, group: str, serial: str) -> bool:
    """Check SSN ranges SSA never assigns.

    Area 000, 666, and 900-999 are invalid, as are group 00 and
    serial 0000.
    """
    area_number = int(area)
    if area_number == 0 or area_number == 666 or area_number >= 900:
        return False
    return group != "00" and serial != "0000"


def find_sensitive_patterns(text: str) -> list[str]:
    """Return sensitive values found in text, in order, deduplicated."""
    found: list[str] = []
    for match in SSN_RE.finditer(text):
        if _valid_ssn(*match.groups()) and match.group() not in found:
            found.append(match.group())
    for match in EMAIL_RE.finditer(text):
        if match.group() not in found:
            found.append(match.group())
    return found


def _finding(source: str, value: str) -> RedactionType:
    """Build a document-level finding.

    Page 0 is the documented convention for findings that are not
    on any page; the zero box marks that there is no page location.
    The source prefix says where to remove the value.
    """
    return {"bbox": (0.0, 0.0, 0.0, 0.0), "text": f"{source}: {value}"}


def get_metadata_leaks(pdf: Document) -> list[RedactionType]:
    """Find sensitive patterns in metadata, XMP, and attachments."""
    leaks: list[RedactionType] = []
    seen: set[str] = set()

    def add(source: str, text: str) -> None:
        for value in find_sensitive_patterns(text):
            finding = _finding(source, value)
            if finding["text"] not in seen:
                seen.add(finding["text"])
                leaks.append(finding)

    metadata = pdf.metadata or {}
    for field in METADATA_FIELDS:
        value = metadata.get(field)
        if value:
            add(f"metadata {field}", value)

    try:
        xml_metadata = pdf.get_xml_metadata()
    except Exception:  # noqa: BLE001 - malformed XMP must not abort
        xml_metadata = ""
    if xml_metadata:
        add("metadata xmp", xml_metadata)

    for index in range(pdf.embfile_count()):
        info = pdf.embfile_info(index)
        name = info.get("filename") or info.get("name") or ""
        if name:
            add("embedded file name", name)
        description = info.get("description") or ""
        # PyMuPDF defaults the description to the filename; scanning
        # it again would only duplicate the name finding.
        if description and description != name:
            add("embedded file description", description)
        try:
            content = pdf.embfile_get(index)
        except Exception:  # noqa: BLE001 - one bad attachment, keep going
            continue
        text = content[:MAX_ATTACHMENT_SCAN_BYTES].decode(
            "utf-8", errors="ignore"
        )
        # Name the file only when its name is itself clean, so a
        # sensitive filename is not repeated in other findings.
        if name and not find_sensitive_patterns(name):
            source = f"embedded file {name}"
        else:
            source = "embedded file content"
        add(source, text)

    return leaks
