"""Custom types for MyPy."""

from collections.abc import Iterable
from typing import TypedDict

from pymupdf import Rect


class DrawnRect(Rect):
    """A rectangle around something drawn on a page, like a box or some text.

    :param bbox: The coordinates of the rectangle
    :param seqno: When it was drawn. Higher numbers are drawn on top of lower.
    :param fill: The color it was drawn in
    """

    def __init__(
        self, bbox: Iterable[float], seqno: int, fill: tuple[float, ...]
    ) -> None:
        """Create a DrawnRect."""
        super().__init__(bbox)
        self.seqno = seqno
        self.fill = fill


class RedactionType(TypedDict):
    """A type for a redaction."""

    bbox: tuple[float, ...]
    text: str


# The type used for the top-level dictionary of all redactions for a document
PdfRedactionsDict = dict[int, list[RedactionType]]


class CharDictType(TypedDict):
    """A type for a character dictionary."""

    rect: DrawnRect
    c: str
