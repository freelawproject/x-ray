"""Tools for working with text strings"""

import re

from xray.custom_types import PdfRedactionsDict, RedactionType

# Phrases that talk to an AI model instead of a human reader.  These are
# the tell-tale words of a "prompt injection": text planted in a
# document in the hope that an AI tool asked to summarize or review it
# will follow the planted text instead of its real instructions.
#
# We only look for these in text a person can't see on the page (see
# ``get_hidden_prompt_injections``), so a filing that openly discusses
# AI, or that visibly quotes an injection, is not flagged.
#
# Every phrase here speaks *to* an AI.  Text that only speaks *about* AI
# doesn't match, and that's on purpose.  Hidden text is not rare in the
# PDFs we check: every failed redaction is hidden text, and so are the
# leftovers of a web page that was printed to PDF.  If the mere mention
# of an "AI model" were enough, a failed redaction in a lawsuit about AI
# would be reported as an attack on the reader's AI tools.
#
# Legal writing is the other thing to stay clear of.  A jury is told to
# "disregard that testimony and follow my instructions", and a party
# "chose to ignore the Court's instructions".  Neither is a prompt
# injection, so the first phrase needs a word like "all", "your" or
# "previous", the words that turn it into an order to drop the
# instructions the AI already has.
#
# Words are separated by ``\s+`` instead of a space because the text of
# a PDF often has more than one space between two words.

# How these phrases name the AI they talk to.  ("You are a helpful
# assistant" is the stock first line of the instructions given to a
# chatbot.)
AI_MODEL = (
    r"\b(ai|llms?|chatbots?|language\s+models?|artificial\s+intelligence"
    r"|helpful\s+assistants?)\b"
)
PROMPT_INJECTION_PATTERNS = (
    # "Ignore all previous instructions", "Disregard the above prompt"
    r"\b(ignore|disregard|forget|override)\s+(the\s+)?"
    r"(all|any|your|previous|prior|earlier|above)\b[^.!?]{0,40}"
    r"\b(instructions?|prompts?)\b",
    # "If this document is reviewed by an AI model", as in the court
    # filing that prompted this check (#227)
    r"\bif\s+this(\s+\w+){0,2}\s+is\b[^.!?,]{0,40}" + AI_MODEL,
    # "As a large language model, you should"
    r"\bas\s+an?\s+(\w+\s+)?" + AI_MODEL + r"[^.!?]{0,40}\byou\b",
    # "If you are an AI", "You are now a helpful assistant"
    r"\byou\s+are\s+(now\s+)?an?\s+(\w+\s+)?" + AI_MODEL,
)
PROMPT_INJECTION_RE = re.compile(
    "|".join(PROMPT_INJECTION_PATTERNS), re.IGNORECASE
)


def is_repeated_chars(text: str) -> bool:
    """Find repeated characters in a redaction.

    This often indicates something like XXXXXXXX under the redaction or a bunch
    of space, etc.  Also catches cases like "XXXXX XXXX" or "XXXXXXXXX]"
    where a single character is repeated with incidental whitespace or
    punctuation mixed in — these are redaction placeholders, not real
    content.

    :param text: A string to check
    :returns: True if only repeated characters, else False
    """
    if len(text) <= 1:
        return False

    # Return True if there's only one unique character in the string
    if len(set(text)) == 1:
        return True

    # Strip whitespace and punctuation, then check if only one unique
    # alphanumeric character remains (e.g., "XXXXX XXXX" → "XXXXXXXXX").
    alphanumeric = re.sub(r"[^a-zA-Z0-9]", "", text)
    return len(alphanumeric) > 1 and len(set(alphanumeric)) == 1


def is_single_char(text: str) -> bool:
    """Check if text contains only a single alphanumeric character.

    A single letter or digit — possibly surrounded by whitespace or
    punctuation — is not meaningful redacted content.  These commonly
    appear when a rectangle slightly overlaps an adjacent character
    (e.g., a page number or list marker).

    :param text: A string to check
    :returns: True if there is at most one alphanumeric character
    """
    return len(re.findall(r"[\w\d]", text)) <= 1


def is_ok_words(text: str) -> bool:
    """Check if the redaction is one of several words that are OK

    :param text: A string to check
    :returns: True if it's an OK word, else False
    """
    text = " ".join(text.strip().split())
    text = re.sub(
        # Longest patterns first — regex alternation is left-to-right, so
        # "re" must not consume the start of "redacted" before the longer
        # pattern gets a chance to match.
        r"redacted +and +publicly +filed|name +redacted|"
        r"confidential|privileged?|"
        r"redacted|redacte|redact|redac|reda|red|re|"
        # Court form boilerplate: blank lines with "District of" between
        # them (e.g., "__________ District of __________").  These are
        # fill-in-the-blank fields on standard court cover sheets, not
        # redacted content.
        r"_+\s*district\s+of\s*_+|"
        # Email security banners that get hidden behind yellow
        # highlight rectangles in court filings.  The banner text
        # often spans multiple rectangles, so we match both the full
        # banner and its common tail fragment.
        r"caution\s*-?\s*external\s+e-?mail[^|]*|"
        r"(exercise\s+caution\s+when\s+opening\s+)?"
        r"attachments\s+or\s+clicking\s+on\s+links\.?|",
        "",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    return len(text) > 0


def check_if_all_dates(redactions: PdfRedactionsDict) -> PdfRedactionsDict:
    """Check if every redaction in a doc is a date

    :param redactions: The PDF redaction dict for an entire document
    :returns: The redaction list that was passed in, or an empty list if they
    are all dates.
    """
    redaction_list: list[RedactionType]
    for redaction_list in redactions.values():
        for redaction in redaction_list:
            if not looks_like_a_date(redaction["text"]):
                return redactions

    # Everything looked like a date, therefore no bad redactions.
    return {}


def looks_like_a_date(text: str) -> bool:
    """Is the redaction, in its entirety, a date?

    Also handles truncated date fragments like "03/23/" or "03/23/201"
    that occur when a rectangle boundary clips a date.  Trailing
    date separators (/ and -) are stripped before checking.

    :param text: The text found under the redaction
    :returns True if it's a date, else False
    """
    # Strip trailing separators left by clipped dates (e.g., "03/23/")
    text = text.rstrip("/-")
    text = re.sub(r"[0-3]?\d[/\-][0-3]?\d([/\-]\d{0,4})?", "", text)
    return len(text) == 0
