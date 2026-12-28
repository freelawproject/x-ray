"""Utilities for working with PDFs and redactions."""

import re
import typing

import pymupdf
from pymupdf import Page, Rect

from .custom_types import CharDictType, DrawnRect, RedactionType
from .text_utils import is_ok_words, is_repeated_chars

# Disable graphics antialiasing for exact rectangle comparisons, but retain
# normal text antialiasing to avoid expensive monochrome font hinting.
pymupdf.TOOLS.set_aa_level(0)
pymupdf.mupdf.fz_set_text_aa_level(8)

# The biggest page to render all at once. It's about 75MB of RGB pixels, or
# more than 50 letter-size pages. PDF pages can be over 8x bigger.
MAX_PAGE_PIXELS = 25_000_000


def get_good_rectangles(page: Page) -> list[DrawnRect]:
    """Find rectangles in the PDFs that might be redactions.

    Arguments:
        page: The PyMuPDF Page to look for rectangles within.

    Returns:
        A list of DrawnRect objects for each non-white, fully opaque
        rectangle that's big enough to be a possible redaction. If none, returns
        an empty list. Each has the sequence number and fill color of its parent
        drawing. This allows us to later determine if a letter is above or below a
        rectangle or whether it's the same color.
    """
    drawings = page.get_drawings()
    good_rectangles = []
    for drawing in drawings:
        if drawing.get("fill_opacity") is None or drawing["fill_opacity"] != 1:
            # Not opaque. Probably a highlight or similar.
            continue

        if drawing["fill"] is None:
            # Unfilled box (transparent to the eye, but distinct from ones that
            # have opacity of 0).
            continue

        # Each drawing can contain multiple "draw" commands that could be
        # rectangles, lines, quads or curves. Each takes the form of a tuple,
        # where the first item is the type for the object, then the rest of the
        # items in the tuple define the object. In the case of rectangles, the
        # type is "re", and the second key is a pymupdf.Rect object. Gather
        # those here.
        #
        # N.B.: Each _drawing_ also contains a key for "rect" that defines a
        # rectangle around the whole shape. Using that, however, you will get
        # the outer dimensions of multi-line redactions, which will make you
        # sad. For example:
        #
        # +----------------------------------------------------+
        # | some visible letters █████████████████████████████ |
        # | ████████████████████████████████ more letters here |
        # +----------------------------------------------------+
        #
        # If you use the dimensions of the outer rectangle, you will wrongly
        # say that the letters before and after the redaction are badly
        # redacted. Instead, use the rectangles from the "items" key, which in
        # the above example would yield two rectangles ("re" types).
        #
        # Give each one the sequence number and color of its parent drawing.
        rectangles = [
            DrawnRect(item[1], drawing["seqno"], drawing["fill"])
            for item in drawing["items"]
            if item[0] == "re"
        ]

        for rectangle in rectangles:
            if rectangle.y1 <= 43:
                # It's a header, ignore it
                continue

            if all(
                [
                    # Eliminate horizontal lines
                    rectangle.height > 4,
                    # Eliminate vertical lines, like those along margins.
                    rectangle.width > 4,
                ]
            ):
                if rectangle.is_infinite:
                    rectangle.normalize()
                good_rectangles.append(rectangle)
    return good_rectangles


def get_overlap_area(a: Rect, b: Rect) -> float:
    """Get the area shared by two rectangles.

    This is equivalent to abs(a & b), but much faster. That matters because we
    compare every character to every rectangle.

    Arguments:
        a: The first rectangle
        b: The second rectangle

    Returns:
        The size of the overlap, or 0 if they don't overlap.
    """
    width = min(a.x1, b.x1) - max(a.x0, b.x0)
    height = min(a.y1, b.y1) - max(a.y0, b.y0)
    if width <= 0 or height <= 0:
        return 0
    return width * height


def intersects(
    text_rect: DrawnRect,
    rectangles: list[DrawnRect],
    occlusion_threshold: float = 0.0,
) -> bool:
    """Determine if a rectangle intersects is occluded by a list of others.

    Arguments:
        text_rect: The rectangle around the text to check for intersections.
        rectangles: A list of rectangles to check for intersections.
        occlusion_threshold: How much the rectangle must be occluded by at
            least one of the rectangles for it to be considered an intersection, as a
            percentage. E.g., 1.0 means that the bbox must be fully occluded, 0.10
            means it must be 10% occluded. The default, 0.0, means they must intersect
            at least a little.

    Returns:
        True if any part of the bbox intersects with any of the rectangles, else False.
    """
    for rect in rectangles:
        # Only a later rectangle or one with the same color can hide text.
        if rect.seqno <= text_rect.seqno and rect.fill != text_rect.fill:
            continue
        overlap = get_overlap_area(text_rect, rect)
        if overlap > 0 and overlap / abs(text_rect) > occlusion_threshold:
            return True
    return False


def get_intersecting_chars(
    page: Page, rectangles: list[DrawnRect]
) -> list[CharDictType]:
    """Get the chars that are occluded by the rectangles.

    First match each span to its rectangles, then check its characters
    against only those rectangles.

    Arguments:
        page: The PyMuPDF.Page object to inspect
        rectangles: A list of DrawnRect objects from the page (aka the
            redactions).

    Returns:
        A list of characters that are under the rectangles
    """
    if len(rectangles) == 0:
        return []

    spans = page.get_texttrace()
    intersecting_chars = []
    for span in spans:
        span_seq_no = span["seqno"]
        span_color = span["color"]
        span_rect = DrawnRect(span["bbox"], span_seq_no, span_color)
        # A span encloses its characters, so reuse its matching rectangles.
        span_rectangles = [
            rect for rect in rectangles if intersects(span_rect, [rect])
        ]
        if not span_rectangles:
            continue
        for char in span["chars"]:
            char_rect = DrawnRect(char[3], span_seq_no, span_color)
            if intersects(char_rect, span_rectangles, occlusion_threshold=0.8):
                char_dict: CharDictType = {
                    "rect": char_rect,
                    "c": chr(char[0]),
                }
                intersecting_chars.append(char_dict)

    return intersecting_chars


def group_chars_by_rect(
    chars: list[CharDictType],
    rectangles: list[DrawnRect],
) -> list[RedactionType]:
    """Take the chars that intersected with rectangles, and the rectangles they intersected with and group the chars back into words along with the bboxes of the rectangles they intersected with.

    If a char intersects with more than one rectangle, only include it as part of the rectangle with the highest sequence number.

    Arguments:
        chars: The list of character dicts that intersect with rectangles in
            the PDF.
        rectangles: A list of DrawnRect objects from the page (aka the
            redactions).

    Returns:
        A list of dictionaries with keys for the rectangle's BBOX and the
            words underneath it.
    """
    # A problem that we must deal with is stacked rectangles. Imagine a stack
    # of stuff like so:
    #
    #   On top: Some red characters, "ABC"
    #   Then: A white rect
    #   On bottom: A red rect
    #
    # In this case, you can see the letters because they have a white
    # background. It's not a bad redaction, even though the letters intersect
    # with each of the rectangles. These need to get coalesced into a single
    # bad redaction.
    #
    # Reverse-sort the rectangles by sequence number, and eliminate each char
    # as soon as it intersects a rectangle.
    redactions = []
    # Sort the rectangles by reversed sequence key.
    seq_sorted_rects = sorted(rectangles, key=lambda x: x.seqno, reverse=True)
    for rect in seq_sorted_rects:
        redaction: RedactionType = {
            "bbox": (rect.x0, rect.y0, rect.x1, rect.y1),
            "text": "",
        }
        remaining_chars = []
        for char in chars:
            if get_overlap_area(char["rect"], rect) > 0:
                # Assign the character to this rectangle so lower rectangles
                # do not analyze it again.
                redaction["text"] += char["c"]
            else:
                remaining_chars.append(char)
        chars = remaining_chars
        redactions.append(redaction)

    return redactions


@typing.no_type_check  # It gets confused w/filters
def filter_redactions_by_text(
    redactions: list[RedactionType],
) -> list[RedactionType]:
    """Filter out redactions that are not actually bad.

    Arguments:
        redactions: A list of redactions that might be bad

    Returns:
        A (hopefully) smaller list of redactions
    """
    # Isn't just repeated text like XXXX
    redactions = filter(lambda r: not is_repeated_chars(r["text"]), redactions)

    # Has non-whitespace content and isn't blank
    redactions = filter(lambda r: r["text"].strip(), redactions)

    # Has some letters or numbers (isn't just a rectangle
    # with nothing under it)
    redactions = filter(lambda r: re.search(r"[\d\w]", r["text"]), redactions)

    # Has OK words in redaction
    redactions = filter(lambda r: is_ok_words(r["text"]), redactions)

    return list(redactions)


def filter_redactions_by_pixmap(
    redactions: list[RedactionType],
    page: Page,
) -> list[RedactionType]:
    """Keep the redactions that render as a single, solid color.

    Anything else in the box, like visible text, means it isn't a bad
    redaction. The page is rendered once, since that's the slow part, and each
    redaction is then compared to a rendering of just its rectangle. Comparing
    to a rendered rectangle, instead of checking that the box is one color,
    avoids false negatives when the rectangle's edges don't align to pixels.

    To limit memory use, huge pages aren't rendered all at once. Instead, only
    the area around each redaction is.

    Arguments:
        redactions: A list of redactions that might be bad
        page: The PyMuPDF.Page object where the bad redactions might be

    Returns:
        The redactions, if they are valid
    """
    if not redactions:
        return []

    # Redaction boxes use unrotated coordinates, so undo any page rotation.
    page_rect = page.rect * page.derotation_matrix
    page_pixmap = None
    if abs(page_rect) <= MAX_PAGE_PIXELS:
        page_pixmap = page.get_pixmap(
            matrix=page.derotation_matrix, colorspace=pymupdf.csRGB
        )
    bad_redactions = []
    with pymupdf.open() as scratch_pdf:
        for redaction in redactions:
            visible_rect = page_rect & redaction["bbox"]
            if visible_rect.is_empty:
                # It's entirely off the page.
                continue

            # Get the part of the page that contains the redaction.
            if page_pixmap is None:
                actual = page.get_pixmap(
                    matrix=page.derotation_matrix,
                    colorspace=pymupdf.csRGB,
                    # Unlike the bbox, the clip must include page rotation.
                    clip=visible_rect * page.rotation_matrix,
                )
            else:
                actual = pymupdf.Pixmap(
                    pymupdf.csRGB,
                    visible_rect.irect & page_pixmap.irect,
                    False,
                )
                actual.copy(page_pixmap, actual.irect)
            color = actual.pixel(actual.width // 2, actual.height // 2)

            # Draw the same rectangle by itself, in the color at its center.
            scratch_page = scratch_pdf.new_page(
                width=page_rect.width, height=page_rect.height
            )
            scratch_page.draw_rect(
                redaction["bbox"],
                color=None,
                fill=[channel / 255 for channel in color],
            )
            expected = scratch_page.get_pixmap(
                colorspace=pymupdf.csRGB, clip=actual.irect, alpha=True
            )

            # Ignore any pixels at the edges that the rectangle doesn't paint.
            mask = pymupdf.Pixmap(None, expected)
            masked = pymupdf.Pixmap(actual, mask)
            if masked.samples == expected.samples:
                bad_redactions.append(redaction)
    return bad_redactions


def get_bad_redactions(page: Page) -> list[RedactionType]:
    """Get the bad redactions for a page from a PDF.

    Arguments:
        page: The PyMuPDF.Page from a PDF

    Returns:
        A list of char objects that are under the rectangles. Each is a
            dict that has an origin, bbox, and a character.
    """
    good_rectangles = get_good_rectangles(page)
    intersecting_chars = get_intersecting_chars(page, good_rectangles)
    redactions = group_chars_by_rect(intersecting_chars, good_rectangles)
    bad_redactions = filter_redactions_by_text(redactions)
    return filter_redactions_by_pixmap(bad_redactions, page)
