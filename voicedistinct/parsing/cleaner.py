import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

_BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
    "li", "blockquote", "section", "article", "pre", "td", "figcaption",
}
_INVISIBLE = re.compile(
    "[" + "".join(chr(c) for c in (0x200B, 0x200C, 0x200D, 0xFEFF, 0x00AD)) + "]"
)
_SPACES = re.compile(r"[ \t\r\f\v]+")


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head", "noscript"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    root = soup.body or soup
    lines: list[str] = []

    def leaf_lines(el: Tag) -> None:
        for line in el.get_text(" ").split("\n"):
            line = _SPACES.sub(" ", line).strip()
            if line:
                lines.append(line)

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                text = str(child).strip()
                if text:
                    lines.append(text)
            elif isinstance(child, Tag):
                if child.name in _BLOCK_TAGS and any(
                    d.name in _BLOCK_TAGS for d in child.find_all(True)
                ):
                    walk(child)
                else:
                    leaf_lines(child)

    walk(root)
    return "\n".join(lines)


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE.sub("", text)
    out: list[str] = []
    pending_blank = False
    for raw in text.split("\n"):
        line = _SPACES.sub(" ", raw).strip()
        if line:
            if pending_blank and out:
                out.append("")
            out.append(line)
            pending_blank = False
        else:
            pending_blank = True
    return "\n".join(out)