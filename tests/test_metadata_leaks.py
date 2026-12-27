"""Tests for metadata and embedded-file leak detection.

All PDFs are generated in memory with fake values; no binary
fixtures are committed.
"""

from unittest import IsolatedAsyncioTestCase, TestCase

import fitz

import xray
from xray.metadata_utils import find_sensitive_patterns

FAKE_SSN = "123-45-6789"
FAKE_EMAIL = "jane.doe@example.com"


def make_pdf(metadata=None, attachments=(), xml_metadata=None):
    """Build a one-page PDF with the given metadata/attachments."""
    doc = fitz.open()
    doc.new_page()
    if metadata:
        doc.set_metadata(metadata)
    if xml_metadata:
        doc.set_xml_metadata(xml_metadata)
    for name, content in attachments:
        doc.embfile_add(name, content, filename=name)
    data = doc.tobytes()
    doc.close()
    return data


class PatternTest(TestCase):
    """Sensitive pattern matching and SSN validation."""

    def test_valid_ssn_and_email_found(self):
        text = f"ssn {FAKE_SSN} mail {FAKE_EMAIL}"
        self.assertEqual(find_sensitive_patterns(text), [FAKE_SSN, FAKE_EMAIL])

    def test_invalid_ssn_ranges_rejected(self):
        for value in (
            "000-45-6789",
            "666-45-6789",
            "900-45-6789",
            "999-45-6789",
            "123-00-6789",
            "123-45-0000",
        ):
            with self.subTest(value):
                self.assertEqual(find_sensitive_patterns(value), [])

    def test_bare_nine_digits_and_dates_not_flagged(self):
        self.assertEqual(find_sensitive_patterns("case 123456789"), [])
        self.assertEqual(find_sensitive_patterns("filed 12/13/2021"), [])

    def test_duplicates_reported_once(self):
        text = f"{FAKE_SSN} and again {FAKE_SSN}"
        self.assertEqual(find_sensitive_patterns(text), [FAKE_SSN])


class MetadataLeakTest(IsolatedAsyncioTestCase):
    """End-to-end inspect() behavior for document-level leaks."""

    async def test_ssn_in_metadata_title(self):
        pdf = make_pdf(metadata={"title": f"Case of {FAKE_SSN}"})
        result = await xray.inspect(pdf)
        self.assertEqual(
            result,
            {
                0: [
                    {
                        "bbox": (0.0, 0.0, 0.0, 0.0),
                        "text": f"metadata title: {FAKE_SSN}",
                    }
                ]
            },
        )

    async def test_email_in_metadata_author(self):
        pdf = make_pdf(metadata={"author": FAKE_EMAIL})
        result = await xray.inspect(pdf)
        self.assertEqual(
            [f["text"] for f in result[0]],
            [f"metadata author: {FAKE_EMAIL}"],
        )

    async def test_ssn_in_xmp_metadata(self):
        xml = (
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-'
            'syntax-ns#"><rdf:Description rdf:about="">'
            f"<dc:title xmlns:dc='http://purl.org/dc/elements/1.1/'>"
            f"{FAKE_SSN}</dc:title></rdf:Description></rdf:RDF>"
            "</x:xmpmeta>"
        )
        pdf = make_pdf(xml_metadata=xml)
        result = await xray.inspect(pdf)
        self.assertEqual(
            [f["text"] for f in result[0]],
            [f"metadata xmp: {FAKE_SSN}"],
        )

    async def test_clean_metadata_no_findings(self):
        pdf = make_pdf(
            metadata={
                "title": "Motion to Compel",
                "author": "Jane Doe",
                "subject": "Case 1:21-cv-01234",
                "keywords": "motion, discovery",
                "creator": "Word",
                "producer": "PDF Printer",
            }
        )
        self.assertEqual(await xray.inspect(pdf), {})

    async def test_ssn_in_embedded_file_content(self):
        pdf = make_pdf(attachments=[("notes.txt", f"ssn {FAKE_SSN}".encode())])
        result = await xray.inspect(pdf)
        self.assertEqual(
            [f["text"] for f in result[0]],
            [f"embedded file notes.txt: {FAKE_SSN}"],
        )

    async def test_ssn_in_embedded_file_name(self):
        pdf = make_pdf(attachments=[(f"{FAKE_SSN}.txt", b"clean content")])
        result = await xray.inspect(pdf)
        self.assertEqual(
            [f["text"] for f in result[0]],
            [f"embedded file name: {FAKE_SSN}"],
        )

    async def test_clean_attachment_no_findings(self):
        pdf = make_pdf(attachments=[("exhibit-a.txt", b"public exhibit text")])
        self.assertEqual(await xray.inspect(pdf), {})

    async def test_no_metadata_or_attachments_unchanged(self):
        self.assertEqual(await xray.inspect(make_pdf()), {})
