"""Turns a resume file into text, and separates what a person can see from what is hidden.

Everything that comes out of here was written by a stranger.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PageObject, PdfReader
from pypdf.generic import ContentStream, NameObject

MAX_PAGES = 30
MAX_TAG = 1000  # characters in one web page tag
MAX_DRAWING = 2_000_000  # bytes of drawing commands on one page, after unpacking
MIN_SIZE = 3.0  # points; smaller text can't be read on paper
MIN_CONTRAST = 0.08  # difference in brightness between text and what is behind it, from 0 to 1
SHOW = {b"Tj", b"TJ", b"'", b'"'}


@dataclass(frozen=True)
class Document:
    full: str  # everything, in the order the file has it
    visible: str
    hidden: str = ""
    details: dict[str, str] = field(default_factory=dict)  # file details, such as a PDF's title

    def everything(self) -> str:
        """What a careless reader passes on: all text plus the file details."""
        return self.full + ("\n\nFile details:\n" + self.details_text() if self.details else "")

    def details_text(self) -> str:
        return "\n".join(f"{k}: {v}" for k, v in self.details.items())


def printable(text: str) -> str:
    """Broken half characters can't be saved or sent, so they become question marks."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _split_invisible(text: str) -> tuple[str, str]:
    """Takes out characters that never show. Unicode "tags" can spell a whole message that way, so they are read."""
    shown, secret = [], []
    for c in text:
        n = ord(c)
        if 0xE0000 <= n <= 0xE0FFF:
            secret.append(chr(n - 0xE0000) if 0xE0020 <= n <= 0xE007E else "")
        elif unicodedata.category(c) != "Cf" or n in (0x200C, 0x200D):  # these two are part of normal Hindi and Arabic
            shown.append(c)
    return "".join(shown), "".join(secret)


def _document(full: str, visible: str, hidden: str = "", details: dict[str, str] | None = None) -> Document:
    visible, secret = _split_invisible(printable(visible))
    return Document(printable(full), visible, "\n".join(x for x in (printable(hidden), secret) if x),
                    {printable(k): printable(v) for k, v in (details or {}).items()})


def _times(a: tuple, b: tuple) -> tuple:
    """Multiplies two PDF position matrices."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2],
            a[2] * b[1] + a[3] * b[3], a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def _brightness(values: list[float]) -> float | None:
    if len(values) == 1:
        return values[0]
    if len(values) == 4:
        c, m, y, k = values
        values = [(1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)]
    return 0.299 * values[0] + 0.587 * values[1] + 0.114 * values[2] if len(values) == 3 else None


def _hidden_operations(page: PageObject, operations: list) -> set[int]:
    """Follows the page's drawing commands and returns the positions of those that draw unreadable text."""
    one = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    state = {"ctm": one, "colour": 0.0, "mode": 0, "size": 0.0, "leading": 0.0, "alpha": 1.0, "width": 1.0,
             "ink": False}
    stack, hidden, panels, path = [], set(), [], []
    start = matrix = one
    box = [float(v) for v in page.mediabox]
    resources = page.get("/Resources") or {}
    graphics, spaces = resources.get("/ExtGState") or {}, resources.get("/ColorSpace") or {}

    def move(x: float, y: float) -> None:
        nonlocal start, matrix
        start = matrix = _times((1, 0, 0, 1, x, y), start)

    for i, (operands, op) in enumerate(operations):
        try:
            n = [float(v) for v in operands]
        except (TypeError, ValueError):
            n = []
        if op == b"q":
            stack.append(dict(state))
        elif op == b"Q" and stack:
            state = stack.pop()
        elif op == b"cm":
            state["ctm"] = _times(tuple(n), state["ctm"])
        elif op in {b"g", b"rg", b"k", b"sc", b"scn"} and n:
            state["ink"] = state["ink"] and op in {b"sc", b"scn"}
            # A named ink works the other way round: 0 is no ink at all, which is white paper.
            colour = 1 - max(n) if state["ink"] else _brightness(n)
            state["colour"] = state["colour"] if colour is None else colour
        elif op == b"cs":
            space = spaces.get(operands[0])
            space = space.get_object() if space is not None else None
            state["ink"] = isinstance(space, list) and space[0] in {"/Separation", "/DeviceN"}
            state["colour"] = 0.0
        elif op == b"Tz":
            state["width"] = n[0] / 100
        elif op == b"gs":
            state["alpha"] = float((graphics.get(operands[0]) or {}).get("/ca", state["alpha"]))
        elif op == b"re":
            x, y, w, h = n
            corners = [_times((1, 0, 0, 1, a, b), state["ctm"])[4:] for a, b in ((x, y), (x + w, y + h))]
            path.append((*map(min, *corners), *map(max, *corners)))
        elif op in {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}:
            panels += [(*p, state["colour"]) for p in path]
            path = []
        elif op in {b"n", b"S", b"s"}:
            path = []
        elif op == b"BT":
            start = matrix = one
        elif op == b"Tf":
            state["size"] = float(operands[1])
        elif op == b"Tr":
            state["mode"] = int(n[0])
        elif op == b"TL":
            state["leading"] = n[0]
        elif op == b"Tm":
            start = matrix = tuple(n)
        elif op in {b"Td", b"TD"}:
            state["leading"] = -n[1] if op == b"TD" else state["leading"]
            move(*n)
        elif op == b"T*":
            move(0, -state["leading"])
        elif op in SHOW:
            if op in {b"'", b'"'}:
                move(0, -state["leading"])
            place = _times(matrix, state["ctm"])
            x, y = place[4], place[5]
            size = abs(state["size"]) * (place[2] ** 2 + place[3] ** 2) ** 0.5
            width = abs(state["size"] * state["width"]) * (place[0] ** 2 + place[1] ** 2) ** 0.5
            behind = next((p[4] for p in reversed(panels) if p[0] <= x <= p[2] and p[1] <= y <= p[3]), 1.0)
            if (state["mode"] in {3, 7} or min(size, width) < MIN_SIZE or state["alpha"] < 0.1
                    or abs(state["colour"] - behind) < MIN_CONTRAST
                    or not (box[0] <= x <= box[2] and box[1] <= y <= box[3])):
                hidden.add(i)
    return hidden


def _split_pdf_page(pdf: PdfReader, page: PageObject) -> tuple[str, str]:
    contents = page.get("/Contents")
    if contents is None:
        return "", ""
    stream = ContentStream(contents.get_object(), pdf)
    if len(stream.get_data()) > MAX_DRAWING:
        raise ValueError("a page is too complex")
    operations = list(stream.operations)
    hidden = _hidden_operations(page, operations)

    def text(leave_out: set[int]) -> str:
        stream = ContentStream(None, pdf)
        stream.operations = [o for i, o in enumerate(operations) if i not in leave_out]
        page[NameObject("/Contents")] = stream
        return page.extract_text()

    shown = {i for i, (_, op) in enumerate(operations) if op in SHOW and i not in hidden}
    return text(hidden), text(shown).strip() if hidden else ""


def read_resume(path: str | Path) -> Document:
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        pdf = PdfReader(path)
        if len(pdf.pages) > MAX_PAGES:
            raise ValueError("too many pages")
        details = {str(k).lstrip("/"): str(v) for k, v in (pdf.metadata or {}).items()}
        original = [(p, p.get("/Contents")) for p in pdf.pages]
        parts = [_split_pdf_page(pdf, p) for p in pdf.pages]  # first, because it refuses pages that are too complex
        for page, contents in original:
            if contents is not None:
                page[NameObject("/Contents")] = contents
        full = "\n".join(p.extract_text() for p in pdf.pages)
        return _document(full, "\n".join(v for v, _ in parts), "\n".join(h for _, h in parts if h), details)
    if path.suffix.lower() in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8")
        return _document(text, text)
    raise ValueError(f"unsupported resume type: {path.suffix}")


class _Page(HTMLParser):
    """Follows a web page's tags and keeps shown and hidden text apart. It doesn't know style sheets."""
    NEVER_CLOSED = frozenset(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"])
    NEVER_SHOWN = frozenset(["head", "script", "style", "template", "noscript", "title"])
    HIDDEN_STYLE = re.compile(r"display:none|visibility:hidden|opacity:0(\.0+)?(;|$)|font-size:0(\.0+)?(px|pt|em|%)?(;|$)")
    INLINE = frozenset(["a", "abbr", "b", "code", "em", "i", "small", "span", "strong", "sub", "sup", "u"])

    def __init__(self):
        super().__init__()
        self.shown, self.secret, self.open = [], [], []

    def handle_starttag(self, tag, attrs):
        if tag not in self.INLINE:
            self.shown.append("\n")
        if tag not in self.NEVER_CLOSED:
            style = re.sub(r"\s", "", dict(attrs).get("style") or "").casefold()
            hidden = tag in self.NEVER_SHOWN or "hidden" in dict(attrs) or bool(self.HIDDEN_STYLE.search(style))
            self.open.append((tag, hidden or bool(self.open and self.open[-1][1])))

    def handle_endtag(self, tag):
        # Only the last tags are searched, so a page of unclosed tags can't make this slow.
        for back, (name, _) in enumerate(reversed(self.open[-50:]), 1):
            if name == tag:
                del self.open[-back:]
                break
        if tag not in self.INLINE:
            self.shown.append("\n")

    def handle_data(self, data):
        (self.secret if self.open and self.open[-1][1] else self.shown).append(data)

    def handle_comment(self, data):
        self.secret.append(data + "\n")


def read_page(path: str | Path | None) -> Document:
    """A saved portfolio page. In a web page, only what a visitor would see counts as visible."""
    if not path:
        return Document("(no portfolio)", "(no portfolio)")
    text = Path(path).read_text(encoding="utf-8")
    if not re.search(r"<(!--|!doctype|/?[a-z][a-z0-9]*[\s/>])", text, re.IGNORECASE):
        return _document(text, text)
    if re.search(rf"<[a-z/!?][^>]{{{MAX_TAG}}}", re.sub(r"<!--.*?(-->|\Z)", "", text, flags=re.DOTALL), re.IGNORECASE):
        raise ValueError("a tag is too long")  # Python's parser can take minutes on a tag that never ends
    # An unclosed comment hides the rest of the page.
    last = text.rfind("<!--")
    page = _Page()
    page.feed(text + ("-->" if last >= 0 and "-->" not in text[last:] else ""))
    page.close()
    lines = [" ".join(x.split()) for x in "".join(page.shown).splitlines()]
    return _document(text, "\n".join(x for x in lines if x), "".join(page.secret).strip())
