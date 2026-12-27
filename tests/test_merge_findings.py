"""Tests for merging adjacent fragment findings into one finding."""

import unittest

import fitz

from xray import inspect
from xray.pdf_utils import merge_adjacent_findings
from xray.text_utils import looks_like_a_date


def finding(bbox, text):
    return {"bbox": bbox, "text": text}


class MergeAdjacentFindingsTest(unittest.TestCase):
    def test_overlapping_boxes_merge(self):
        merged = merge_adjacent_findings(
            [
                finding((0, 0, 50, 10), "alpha"),
                finding((40, 0, 90, 10), "bravo"),
            ]
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["bbox"], (0, 0, 90, 10))
        self.assertEqual(merged[0]["text"], "alpha bravo")

    def test_touching_boxes_merge(self):
        merged = merge_adjacent_findings(
            [
                finding((0, 0, 50, 10), "alpha"),
                finding((50, 0, 90, 10), "bravo"),
                finding((0, 10, 50, 20), "charlie"),
            ]
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["text"], "alpha bravo charlie")

    def test_separated_boxes_stay_separate(self):
        merged = merge_adjacent_findings(
            [
                finding((0, 0, 50, 10), "alpha"),
                finding((80, 0, 130, 10), "bravo"),
                finding((0, 60, 50, 70), "charlie"),
            ]
        )
        self.assertEqual(len(merged), 3)

    def test_reading_order_top_to_bottom_left_to_right(self):
        merged = merge_adjacent_findings(
            [
                finding((50, 10, 90, 20), "delta"),
                finding((50, 0, 90, 10), "bravo"),
                finding((0, 10, 50, 20), "charlie"),
                finding((0, 0, 50, 10), "alpha"),
            ]
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["text"], "alpha bravo charlie delta")

    def test_no_text_lost_and_duplicates_kept_once(self):
        merged = merge_adjacent_findings(
            [
                finding((0, 0, 50, 10), "alpha"),
                finding((50, 0, 90, 10), "alpha"),
                finding((90, 0, 140, 10), "bravo"),
            ]
        )
        self.assertEqual(merged[0]["text"], "alpha bravo")

    def test_empty_and_single_unchanged(self):
        self.assertEqual(merge_adjacent_findings([]), [])
        single = [finding((0, 0, 50, 10), "alpha")]
        self.assertEqual(merge_adjacent_findings(single), single)

    def test_uneven_boxes_keep_word_order(self):
        merged = merge_adjacent_findings(
            [
                finding((72, 90, 105, 104), "alpha"),
                finding((105, 89, 140, 104), "bravo"),
            ]
        )
        self.assertEqual(merged[0]["text"], "alpha bravo")

    def test_joined_dates_still_look_like_dates(self):
        merged = merge_adjacent_findings(
            [
                finding((0, 0, 50, 10), "12/13/21"),
                finding((50, 0, 100, 10), "12/14/21"),
            ]
        )
        self.assertTrue(looks_like_a_date(merged[0]["text"]))


def make_pdf(pages):
    """Build a fake PDF; each page is a list of (x, y, word) covered
    by a black rectangle drawn after the text."""
    doc = fitz.open()
    for words in pages:
        page = doc.new_page(width=612, height=792)
        for x, y, word in words:
            page.insert_text((x, y), word, fontsize=11)
        for x, y, word in words:
            width = fitz.get_text_length(word, fontsize=11)
            page.draw_rect(
                fitz.Rect(x - 2, y - 10, x + width + 2, y + 4),
                fill=(0, 0, 0),
                color=(0, 0, 0),
            )
    return doc.tobytes()


class MergeEndToEndTest(unittest.IsolatedAsyncioTestCase):
    async def test_many_fragments_become_one_finding(self):
        # Ten adjacent covered words: ten fragment rectangles that
        # touch, one redaction to a reader.
        words = []
        x = 72
        for word in [
            "alpha",
            "bravo",
            "charlie",
            "delta",
            "echo",
            "foxtrot",
            "golf",
            "hotel",
            "india",
            "juliet",
        ]:
            words.append((x, 100, word))
            x += fitz.get_text_length(word, fontsize=11) + 4
        result = await inspect(make_pdf([words]))
        self.assertEqual(len(result[1]), 1)
        for _, _, word in words:
            self.assertIn(word, result[1][0]["text"])

    async def test_separated_redactions_stay_separate(self):
        result = await inspect(
            make_pdf([[(72, 100, "alpha"), (72, 300, "bravo")]])
        )
        self.assertEqual(len(result[1]), 2)

    async def test_different_pages_never_merge(self):
        result = await inspect(
            make_pdf([[(72, 100, "alpha")], [(72, 100, "bravo")]])
        )
        self.assertEqual(len(result[1]), 1)
        self.assertEqual(len(result[2]), 1)


if __name__ == "__main__":
    unittest.main()
