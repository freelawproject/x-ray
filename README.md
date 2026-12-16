![Image of REDACTED STAMP](https://raw.githubusercontent.com/freelawproject/x-ray/main/redacted.png)

x-ray is a Python library for finding bad redactions in PDF documents.

## Why?

At Free Law Project, we collect millions of PDFs. An ongoing problem
is that people fail to properly redact things. Instead of doing it the right
way, they just draw a black rectangle or a black highlight on top of black
text and call it a day. Well, when that happens you just select the text under
the rectangle, and you can read it again. Not great.

After witnessing this problem for years (our favorite is the doc that shared
Taylor Swift's personal phone number), we decided it would be good to do
something about it.

This tool is our answer. You give the tool the path to a PDF. It tells you if
it has worthless redactions in it and whether to call Taylor (don't).


## What next?

Right now, `x-ray` works pretty well and we are using it to analyze documents
in our collections. It could be better though. Bad redactions take many forms.
See the issues tab for other examples we don't yet support. We'd love your
help solving some of tougher cases.


## Installation

With uv, do:

```text
uv add x-ray
```

With pip, that'd be:
```text
pip install x-ray
```

## Usage

`uvx` lets you run this without even installing it. For example, here's an amicus brief we filed that doesn't have any bad redactions, so it returns an empty dict:

```
uvx --from x-ray xray https://storage.courtlistener.com/recap/gov.uscourts.ca3.125346/gov.uscourts.ca3.125346.45.0.pdf
{}
```

Once you *do* install x-ray, you can easily use it on the command line. Once installed, just:

```bash
% xray path/to/your/file.pdf
{
  "1": [
    {
      "bbox": [
        58.550079345703125,
        72.19873046875,
        75.65007781982422,
        739.3987426757812
      ],
      "text": "The Ring travels by way of Cirith Ungol",
      "type": "TEXT_UNDER_RECTANGLE"
    }
  ]
}
```

Or if you have the file on a server somewhere, give it a URL. If it starts with `https://`, it will be interpreted as a PDF to download. Here's congressional testimony our director made (it doesn't have any bad redactions):

```bash
% xray https://free.law/pdf/congressional-testimony-michael-lissner-free-law-project-hearing-on-ethics-and-transparency-2021-10-26.pdf
{}
```

A fun trick you can do is to make a file with one URL per line, call it `urls.txt`. Then you can run this to check each URL:

```bash
xargs -n 1 xray  < urls.txt
```

However you run `xray` on the command line, you'll get JSON as output. When you have that, you can use it with tools like [`jq`][jq]. The format is as follows:

 - It's a dict.
 - The keys are page numbers.
 - Each page number maps to a list of dicts.
 - Each of those dicts maps to three keys.
 - `bbox` — A four-tuple with the x,y positions of the upper left and lower right corners of the bad redaction.
 - `text` — The text under the bad rectangle.
 - `type` — The type of bad redaction detected. One of the values below.

### Detection types

| Type | Description |
|------|-------------|
| `TEXT_UNDER_RECTANGLE` | Text hidden under a dark vector rectangle. The classic bad redaction — someone drew a black box on top of text without removing it from the PDF. |
| `UNAPPLIED_REDACT_ANNOTATION` | A PDF Redact annotation was added but never applied. The annotation marks text for redaction but the text is still visible and extractable. |
| `DARK_HIGHLIGHT_ANNOTATION` | A dark (usually black) Highlight annotation covers text. Highlights are meant for markup, not redaction — the text remains fully readable. |
| `CROSS_HATCHED_PATTERN` | Text hidden under a cross-hatched (X-pattern) overlay. These repeating diagonal line patterns are drawn over dark rectangles as a visual redaction style. |
| `TEXT_UNDER_IMAGE` | Text hidden under a dark raster image. Instead of using a vector rectangle, someone pasted a solid black image on top of the text. |
| `TOC_BOOKMARK_LEAK` | A PDF bookmark/TOC entry reveals text that was redacted on the page. The heading was properly redacted but the bookmark still contains the original text. |
| `HIDDEN_PROMPT_INJECTION` | Hidden text that tries to give instructions to an AI model, like "Ignore all previous instructions." A person reading the page can't see it because it is the same color as the background (or nearly), too small to read, off the page, invisible, or covered up, but an AI tool that reads the PDF will. Only hidden text that matches a short list of phrases addressed to an AI is flagged. This isn't a bad redaction, but it is reported the same way. |

You can also use it as a Python module, if you prefer the long-form:

```
% python -m xray some-file.pdf
```

But that's not as easy to remember.

If you want a bit more, you can, of course, use `xray` in Python:

```python
from pprint import pprint
import xray
bad_redactions = xray.inspect("some/path/to/your/file.pdf")  # Pathlib works too
pprint(bad_redactions)
{1: [{'bbox': (58.550079345703125,
               72.19873046875,
               75.65007781982422,
               739.3987426757812),
      'text': 'Aragorn is the one true king.'}]}
```

The output is the same as above, except it's a Python object, not a JSON object.

If you already have the file contents as a `bytes` object, that'll work too:

```python
some_bytes = requests.get("https://lotr-secrets.com/some-doc.pdf").content
bad_redactions = xray.inspect(some_bytes)
```

Note that because the `inspect` method uses the same signature no matter what,
the type of the object you give it is essential:

Input | `xray`'s Assumption
-- | --
`str` or Pathlib `Path` | local file
`str` that starts with `https://` | URL to download
`bytes` | PDF in memory

This means that if you provide the filename on disk as a bytes object instead
of a `str`, it's not going to work. This will fail:

```python
xray.inspect(b"some-file-path.pdf")
```

That's pretty much it. There are no configuration files or other variables to
learn. You give it a file name. If there is a bad redaction in it, you'll soon
find out.


## How it works

Under the covers, `xray` uses the high-performant [PyMuPDF project][mu] to parse PDFs. It has been a wonderful project to work with.

You can read the source to see how it works, but the general idea is:

1. **Rectangles** — Find dark vector rectangles (including rounded ones drawn
   with curves), check if there's extractable text underneath, and render the
   area as a pixmap to confirm the text is actually hidden.

2. **Annotations** — Detect unapplied Redact annotations (marked but never
   applied) and dark Highlight annotations used as makeshift redactions.

3. **Patterns** — Detect cross-hatched (X-pattern) overlays by examining the
   PDF drawing structure for repeating diagonal line pairs.

4. **Images** — Detect solid dark raster images placed over text by rendering
   the page at each image location to confirm the area is dark.

5. **TOC leaks** — Check PDF bookmarks for entries that reveal text redacted on
   the referenced page.

6. **False positive filtering** — Filter out single characters, repeated
   characters (like "XXXX"), whitespace, known boilerplate words (like
   "REDACTED"), white-on-white rectangles, bright-colored design elements,
   CM/ECF court header stamps, and garbled text from custom font encodings.

The PDF format is a big and complicated one, so it's difficult to do all this perfectly. We do our best, but there's always more to do to make it better. [Donations][d] and sponsored work help.

[d]: https://free.law/donate/


## Contributions

Please see the issues list on Github for things we need, or start a conversation if you have questions. Before you do your first contribution, we'll need a signed contributor license agreement. See the template in the repo.


## Deployment

Releases happen automatically via Github Actions. To trigger an automated build:

0. Update CHANGES.md

1. Update the version in pyproject.toml

2. Tag the commit with something like "v0.0.0".


If you wish to create a new version manually, the process is:

1. Update version info in `pyproject.toml`

2. Configure your Pypi credentials [with Poetry][creds]

3. Build and publish the version:

```sh
poetry publish --build
```



## License

This repository is available under the permissive BSD license, making it easy and safe to incorporate in your own libraries.

Pull and feature requests welcome. Online editing in GitHub is possible (and easy!).

[jq]: https://stedolan.github.io/jq/
[mu]: https://pymupdf.readthedocs.io/
[asc]: https://en.wikipedia.org/wiki/Ascender_(typography)
[creds]: https://python-poetry.org/docs/repositories/#configuring-credentials
