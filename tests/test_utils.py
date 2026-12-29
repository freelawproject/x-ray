"""X-Ray Tests."""

import unittest
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase, mock

import pymupdf

import xray
from xray.custom_types import DrawnRect
from xray.pdf_utils import (
    get_bad_redactions,
    get_good_rectangles,
    get_intersecting_chars,
    intersects,
)
from xray.text_utils import looks_like_a_date

root_path = Path(__file__).resolve().parent / "assets"


class TextTest(TestCase):
    """Do our text tools work properly?"""

    def test_valid_date_only_checks(self):
        """Test date detection."""
        actual_dates = (
            "12/13/21",
            "12/14/2111",
            "1/1/22",
            "1/1/2022",
            "01-02/2222",  # Fine, whatever
        )
        for d in actual_dates:
            with self.subTest(d):
                self.assertTrue(looks_like_a_date(d))

    def test_invalid_date_only_checks(self):
        """Test invalid date detection."""
        not_dates = (
            "111/11/11",
            "asdf-",
            "asdf 1/1/2022",
        )

        for d in not_dates:
            with self.subTest(d):
                self.assertFalse(looks_like_a_date(d))


class RectTest(TestCase):
    """Do our rectangle-finding utilities work properly?"""

    def test_we_find_rectangles_when_we_should(self):
        """Do we find rectangles we should?"""
        paths = (
            root_path / "rectangles_yes.pdf",
            root_path / "rectangles_yes_2.pdf",
        )
        for path in paths:
            with pymupdf.open(path) as pdf, self.subTest(f"{path=}"):
                page = pdf[0]
                self.assertTrue(get_good_rectangles(page))

    def test_we_do_not_find_rectangles_when_we_should_not(self):
        """Do we not find rectangles we shouldn't?"""
        path = root_path / "rectangles_no.pdf"
        with pymupdf.open(path) as pdf:
            page = pdf[0]
            self.assertFalse(get_good_rectangles(page))


class IntersectionTest(TestCase):
    """Do rectangles intersect properly?"""

    rect = DrawnRect(
        (1, 1, 2, 2),
        seqno=0,  # All other rectangles are on top!
        fill=(1,),
    )

    def test_in_one_of_many(self):
        """Does a bbox inside of one, but not all rectangles intersect?"""
        self.assertTrue(
            intersects(
                self.rect,
                [
                    DrawnRect((0.5, 0.5, 3, 3), 1, (1,)),
                    DrawnRect((3, 3, 4, 4), 1, (1,)),
                ],
            )
        )

    def test_not_in_any(self):
        """Do we return False when things don't intersect?"""
        self.assertFalse(
            intersects(
                self.rect,
                [
                    DrawnRect((3, 3, 4, 4), 1, (1,)),
                    DrawnRect((4, 4, 5, 5), 1, (1,)),
                ],
            )
        )

    def test_in_all(self):
        """Do we return True when the bbox is in all the rects?"""
        self.assertTrue(
            intersects(
                self.rect,
                [
                    DrawnRect((0.5, 0.5, 3, 3), 1, (1,)),
                    DrawnRect((0.6, 0.6, 4, 4), 1, (1,)),
                ],
            )
        )

    def test_partial_intersection(self):
        """Do we return true when only corners intersect?"""
        self.assertTrue(
            intersects(
                self.rect,
                [DrawnRect((0.5, 0.5, 1.5, 1.5), 1, (1,))],
            )
        )


class OcclusionTest(IsolatedAsyncioTestCase):
    """Can we get a list of bad redactions?"""

    def test_finding_bad_redactions(self):
        """Do we find bad redactions?"""
        path = root_path / "rectangles_yes.pdf"
        with pymupdf.open(path) as pdf:
            page = pdf[0]
            chars = get_intersecting_chars(page, get_good_rectangles(page))
        self.assertEqual(len(chars), 64)

    def test_cross_hatches_are_ok(self):
        """Are cross hatched redactions ok?"""
        path = root_path / "bad_cross_hatched_redactions.pdf"
        with pymupdf.open(path) as pdf:
            page = pdf[0]
            chars = get_intersecting_chars(page, get_good_rectangles(page))
        self.assertEqual(len(chars), 639)

    def test_ignoring_partial_occlusions(self):
        """Do we ignore partial occlusions?"""
        path = root_path / "partial_intersections_ok.pdf"
        with pymupdf.open(path) as pdf:
            page = pdf[0]
            chars = get_intersecting_chars(page, get_good_rectangles(page))
        self.assertEqual(len(chars), 0)

    @unittest.expectedFailure
    async def test_overlapping_text(self):
        """Do we find bad redactions with visible text below them?

        This test case is a nasty one. If you look closely at LLC with your
        cursor or, even better, at TROPPER in the heading, you'll see that
        there is hidden text on top of the visible text. TROPPER is fun because
        the hidden text is the correctly spelled word, "TROOPER."

        Anyway, for now we don't support this at all, because our pixmap
        approach sees the visible text below the hidden text, and thinks that
        there's no bad redaction there. Someday, we should fix this, but it
        seems very difficult.
        """
        path = root_path / "hidden_text_on_visible_text.pdf"
        redactions = await xray.inspect(path)
        expected_redaction_count = 2
        self.assertEqual(
            len(list(redactions.values())),
            expected_redaction_count,
        )

    def test_text_on_rectangles_ok(self):
        """Is text on top of an opaque rectangles, wrongly marked as a bad redaction?"""
        # Files selected randomly. Each is numbered sequentially. The number
        # represents the page number from the original doc that these are
        # sampled from.
        paths = (
            "rect_ordering_0.8.pdf",
            "rect_ordering_1.23.pdf",
            "rect_ordering_2.1.pdf",
            "rect_ordering_3.20.pdf",
            "rect_ordering_4.1.pdf",
            "rect_ordering_5.2.pdf",
            "rect_ordering_6.19.pdf",
        )
        for path in paths:
            path = root_path / path
            with self.subTest(f"{path=}"):
                with pymupdf.open(path) as pdf:
                    page = pdf[0]
                    chars = get_bad_redactions(page)
                self.assertEqual(
                    len(chars),
                    0,
                    msg=f"Got bad redaction when no redaction present: {chars}",
                )


class RenderedRedactionTest(TestCase):
    """Do we compare redactions to the rendered page properly?"""

    def test_rectangle_not_aligned_to_pixels(self):
        """Do we handle rectangles with edges that fall between pixels?"""
        for text_on_top, expected in ((False, ["Secret"]), (True, [])):
            with self.subTest(text_on_top=text_on_top), pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((103, 112), "Secret", fontsize=10)
                page.draw_rect(
                    (100.3, 100.3, 160.3, 116.3), color=None, fill=(0, 0, 0)
                )
                if text_on_top:
                    page.insert_text(
                        (103, 112), "Visible", fontsize=10, color=(1, 1, 1)
                    )
                redactions = get_bad_redactions(page)
                self.assertEqual([r["text"] for r in redactions], expected)

    def test_huge_pages(self):
        """Do huge pages get the same results without rendering them whole?"""
        for rotation in (0, 90, 180, 270):
            with (
                self.subTest(rotation=rotation),
                pymupdf.open(root_path / "rectangles_yes.pdf") as pdf,
            ):
                page = pdf[0]
                page.set_rotation(rotation)
                expected = get_bad_redactions(page)
                self.assertEqual(len(expected), 3)
                with mock.patch("xray.pdf_utils.MAX_PAGE_PIXELS", 0):
                    self.assertEqual(get_bad_redactions(page), expected)


class StretchedTextTest(TestCase):
    """Do we find bad redactions when text is stretched?"""

    def test_horizontally_stretched_text(self):
        """Do we find text that's three times wider than normal?"""
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            origin = pymupdf.Point(100, 112)
            page.insert_text(
                origin,
                "Secret",
                fontsize=10,
                morph=(origin, pymupdf.Matrix(3, 1)),
            )
            page.draw_rect((95, 100, 300, 116), color=None, fill=(0, 0, 0))
            redactions = get_bad_redactions(page)
        self.assertEqual([r["text"] for r in redactions], ["Secret"])


class InspectApiTest(IsolatedAsyncioTestCase):
    """Does the API of the inspect method work properly?"""

    async def test_inspect_works_with_path_or_str(self):
        """Does inspect work with a path or a string?"""
        path_str = "rectangles_yes.pdf"
        paths = (
            root_path / path_str,
            str(root_path / path_str),
        )
        for path in paths:
            redactions = await xray.inspect(path)
            self.assertTrue(redactions)

    async def test_inspect_works_with_bytes(self):
        """Does inspect work with bytes?"""
        path = root_path / "rectangles_yes.pdf"
        with path.open("rb") as f:
            data = f.read()

        redactions = await xray.inspect(data)
        self.assertTrue(redactions)


class IntegrationTest(IsolatedAsyncioTestCase):
    """Do our highest-level APIs work?"""

    path = root_path / "rectangles_yes.pdf"

    def test_bad_redactions_on_single_page(self):
        """Do we detect all bad redactions on a single page?"""
        with pymupdf.open(self.path) as pdf:
            page = pdf[0]
            bad_redactions = get_bad_redactions(page)
        expected_bad_redaction_count = 3
        actual_bad_redaction_count = len(bad_redactions)
        self.assertEqual(
            actual_bad_redaction_count,
            expected_bad_redaction_count,
            msg=f"Got {actual_bad_redaction_count} bad redactions, but "
            f"expected {expected_bad_redaction_count}. Redaction data is: "
            f"{bad_redactions}",
        )

    async def test_inspect_method_on_a_filepath(self):
        """Does inspect work on a filepath?"""
        redactions = await xray.inspect(self.path)
        self.assertEqual(len(redactions[1]), 3)

    async def test_bad_redactions_on_rotated_pages(self):
        """Do we find the same bad redactions when a page is rotated?"""
        expected = await xray.inspect(self.path)
        for rotation in (90, 180, 270):
            with self.subTest(rotation=rotation):
                with pymupdf.open(self.path) as pdf:
                    pdf[0].set_rotation(rotation)
                    data = pdf.tobytes()
                self.assertEqual(await xray.inspect(data), expected)

    async def test_tricky_rectangles(self):
        """Check that tricky PDFs don't create false positives.

        These are a variety of tough cases that don't have redactions, but
        which can appear to due to their complexity. When our approach uses
        only rectangles and text from parsing the PDF, each of these examples
        comes back as a false positive. To fix this, we render the relevant
        part of the document as a pixmap and then analyze that for more than
        one color in the box. If we see multiple colors, we know that it's not
        a bad redaction.

        Note that any of these weird PDFs can be inspected with:

            mutools trace some-doc.pdf
        """
        self.maxDiff = None

        # The first digit in these file names is just a counter for the
        # example. The second is the page in the original it was pulled from
        # or the page in the current one (if multi-page) where it caused an
        # issue.
        paths = (
            # The red rectangles in this document are complicated due to
            # non-zero winding rules:
            #
            #   https://en.wikipedia.org/wiki/Nonzero-rule
            #
            # In short, when paths in a drawing overlap, you need a method of
            # figuring out which enclosed parts of the drawing are filled
            # (inside the drawing), and which are not (outside the drawing).
            #
            # PyMuPDF doesn't have a way of determining that at present, so
            # when we look at the two squares in this PDF, it looks like the
            # text that the squares surround is inside of them. That's
            # intuitively true, but due to the winding rules, the surrounded
            # part is actually not inside the drawing, and that's why that part
            # of the rectangles is transparent, not red. In fact, the center of
            # the rectangle is outside of the drawing, and despite the drawing
            # and the text occupying the same x-y space, one does not occlude
            # the other (note that you can plainly see the text).
            #
            # More discussion: https://github.com/pymupdf/PyMuPDF/issues/1355
            "no_bad_redactions.2.1.pdf",
            "no_bad_redactions.3.1.pdf",
            # A white rectangle in this drawing occupies the same location as
            # the text across the top due clipping paths.
            #
            # See: https://github.com/pymupdf/PyMuPDF/issues/1387
            "no_bad_redactions.3.2.pdf",
            "no_bad_redactions.4.1.pdf",
            # Lots of messy stuff starting on page five. The word "Article"
            # says it's white, but it appears black when rendered. Don't know
            # why. Yanking off page 5 using pdftk changes the structure of this
            # one, so it gets to have multiple pages in the test case.
            "no_bad_redactions.5.5.pdf",
            "no_bad_redactions.6.2.pdf",
            # The JS-6 rectangle causes issues
            "no_bad_redactions.7.1.pdf",
            # This one has a big image covering literally everything else, and
            # the image appears to have black rectangles. This doesn't have bad
            # redactions b/c the text under the image is just dates, which are
            # fine. Each text box appears to be wrapped in four lines forming
            # a visible rectangle (but not a Rect object). This test case is
            # important for if we ever start dealing with images in the PDFs,
            # because it should continue *not* having bad redactions. (That'll
            # need to be fixed by handling dates though, probably.)
            "no_bad_redactions.8.1.pdf",
        )
        for path in paths:
            path = root_path / path
            with self.subTest(f"{path=}"):
                redactions = await xray.inspect(path)
                self.assertEqual(
                    redactions,
                    {},
                    msg="Didn't get empty dict when there were no redactions.",
                )

    async def test_whitespace_only_redaction_no_results(self):
        """Do we ignore redactions containing only whitespace chars?"""
        paths = (
            "whitespace_redactions.pdf",
            "whitespace_redactions_2.pdf",
            "whitespace_redaction_with_comma.pdf",
        )
        for path in paths:
            redactions = await xray.inspect(root_path / path)
            self.assertEqual(
                redactions,
                {},
                msg="Didn't get empty dict when encountering exclusively "
                "whitespace-filled redactions.",
            )

    async def test_unfilled_rect(self):
        """Do unfilled boxes (with only borders and no fill) get ignored?"""
        path = root_path / "unfilled_rect.pdf"
        redactions = await xray.inspect(path)
        self.assertEqual(
            redactions,
            {},
            msg="Got redactions 'under' an unfilled rectangle.",
        )

    async def test_ok_words_not_redacted(self):
        """Do ok words count as redactions?"""
        path = root_path / "ok_words.pdf"
        redactions = await xray.inspect(path)
        self.assertEqual(
            redactions,
            {},
            msg="Got redaction even though none in document",
        )

    async def test_multiline_redaction(self):
        """Do we correctly handle multiline redactions?"""
        path = root_path / "multi_line_redaction_ok.pdf"
        redactions = await xray.inspect(path)
        self.assertEqual(
            redactions,
            {},
            msg="Got redactions on a multiline redaction, but shouldn't have.",
        )
