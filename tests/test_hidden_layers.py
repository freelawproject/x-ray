"""
Tests for hidden-layer (optional content group) leak detection.

All PDFs are generated in memory with fake values.
"""

import unittest
from unittest import IsolatedAsyncioTestCase

import fitz

import xray
from xray.layer_utils import get_hidden_layer_redactions


def make_pdf(layers):
    """Build a one-page PDF.

    :param layers: List of (name, on, text) tuples. A name of None
        draws the text with no layer.
    :return: PDF bytes.
    """
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for name, on, text in layers:
        oc = doc.add_ocg(name, on=on) if name else 0
        page.insert_text((72, y), text, fontsize=12, oc=oc)
        y += 30
    data = doc.tobytes()
    doc.close()
    return data


class HiddenLayerTest(IsolatedAsyncioTestCase):
    async def test_off_layer_text_is_reported(self):
        data = make_pdf(
            [
                (None, True, "Visible heading"),
                ("Draft", False, "Fake Person 123-45-6789"),
            ]
        )
        redactions = await xray.inspect(data)
        self.assertEqual(list(redactions), [1])
        self.assertEqual(len(redactions[1]), 1)
        finding = redactions[1][0]
        self.assertIn("123-45-6789", finding["text"])
        self.assertIn('hidden layer "Draft"', finding["text"])
        # Real bbox on the page, not a placeholder.
        self.assertGreater(finding["bbox"][2], finding["bbox"][0])
        self.assertGreater(finding["bbox"][1], 80)

    async def test_on_layer_text_is_not_reported(self):
        data = make_pdf(
            [
                (None, True, "Visible heading"),
                ("Final", True, "Fake Person 123-45-6789"),
            ]
        )
        self.assertEqual(await xray.inspect(data), {})

    async def test_no_layers_no_findings(self):
        data = make_pdf([(None, True, "Visible heading")])
        self.assertEqual(await xray.inspect(data), {})

    async def test_multiple_layers_only_off_reported(self):
        data = make_pdf(
            [
                ("OffOne", False, "First hidden value"),
                ("OnOne", True, "Visible layer value"),
                ("OffTwo", False, "Second hidden value"),
            ]
        )
        redactions = await xray.inspect(data)
        texts = [f["text"] for f in redactions[1]]
        self.assertEqual(len(texts), 2)
        self.assertTrue(any("First hidden value" in t for t in texts))
        self.assertTrue(any("Second hidden value" in t for t in texts))
        self.assertFalse(any("Visible layer value" in t for t in texts))

    async def test_hidden_text_on_second_page(self):
        doc = fitz.open()
        doc.new_page().insert_text((72, 72), "Page one", fontsize=12)
        page = doc.new_page()
        oc = doc.add_ocg("Draft", on=False)
        page.insert_text((72, 72), "Hidden on page two", fontsize=12, oc=oc)
        redactions = await xray.inspect(doc.tobytes())
        self.assertEqual(list(redactions), [2])
        self.assertIn("Hidden on page two", redactions[2][0]["text"])

    async def test_layer_config_is_restored(self):
        data = make_pdf([("Draft", False, "Hidden value here")])
        with fitz.open(stream=data, filetype="pdf") as pdf:
            before = pdf.layer_ui_configs()
            findings = get_hidden_layer_redactions(pdf)
            after = pdf.layer_ui_configs()
            self.assertEqual(before, after)
            self.assertNotIn("Hidden value here", pdf[0].get_text())
        self.assertEqual(len(findings[1]), 1)

    async def test_not_double_reported_with_bad_redaction(self):
        # Hidden text already reported as a bad redaction on the same
        # page/box is not reported a second time.
        data = make_pdf([("Draft", False, "Hidden value here")])
        with fitz.open(stream=data, filetype="pdf") as pdf:
            findings = get_hidden_layer_redactions(pdf)
            bbox = findings[1][0]["bbox"]
            existing = {1: [{"bbox": bbox, "text": "Hidden value here"}]}
            self.assertEqual(get_hidden_layer_redactions(pdf, existing), {})

    async def test_repeated_and_ok_words_not_reported(self):
        data = make_pdf(
            [
                ("Draft", False, "XXXXXXXX"),
                ("Notes", False, "REDACTED"),
            ]
        )
        self.assertEqual(await xray.inspect(data), {})


if __name__ == "__main__":
    unittest.main()
