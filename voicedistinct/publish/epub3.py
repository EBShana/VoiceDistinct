import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape


@dataclass
class ChapterSource:
    title: str
    mp3: Path
    srt: Path


@dataclass
class SrtEntry:
    start_ms: int
    end_ms: int
    text: str


def parse_srt(path: Path) -> list[SrtEntry]:
    entries = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8").strip()):
        lines = block.strip().split("\n")
        if len(lines) < 3 or " --> " not in lines[1]:
            continue
        start, end = lines[1].split(" --> ")
        entries.append(SrtEntry(_parse_time(start), _parse_time(end), "\n".join(lines[2:])))
    return entries


def _parse_time(t: str) -> int:
    h, m, rest = t.split(":")
    s, ms = rest.split(",")
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def _clock(ms: int) -> str:
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h}:{m:02d}:{s:02d}.{ms:03d}"


def _xhtml(idx: int, title: str, entries: list[SrtEntry]) -> str:
    body = []
    for i, e in enumerate(entries):
        text = "<br/>".join(escape(line) for line in e.text.split("\n"))
        if i == 0 and e.text == title:
            body.append(f'<h1 id="s{i}">{text}</h1>')
        else:
            body.append(f'<p id="s{i}">{text}</p>')
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh">\n'
        f"<head><title>{escape(title)}</title>"
        '<link rel="stylesheet" type="text/css" href="../style.css"/></head>\n'
        f'<body><section id="ch{idx:03d}" epub:type="chapter">\n'
        + "\n".join(body)
        + "\n</section></body>\n</html>\n"
    )


def _smil(idx: int, entries: list[SrtEntry]) -> str:
    pars = []
    for i, e in enumerate(entries):
        pars.append(
            f'<par id="p{i}">\n'
            f'<text src="../text/ch{idx:03d}.xhtml#s{i}"/>\n'
            f'<audio src="../audio/ch{idx:03d}.mp3" '
            f'clipBegin="{_clock(e.start_ms)}" clipEnd="{_clock(e.end_ms)}"/>\n'
            f"</par>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<smil xmlns="http://www.w3.org/ns/SMIL" version="3.0" '
        'xmlns:epub="http://www.idpf.org/2007/ops">\n'
        f'<body><seq id="seq{idx:03d}" epub:textref="../text/ch{idx:03d}.xhtml#ch{idx:03d}">\n'
        + "\n".join(pars)
        + "\n</seq></body>\n</smil>\n"
    )


def _opf(
    title: str, author: str, chapters: list[ChapterSource],
    durations_ms: list[int],
) -> str:
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    total = sum(durations_ms)
    meta = [
        f'<dc:identifier id="pub-id">urn:uuid:{uuid.uuid4()}</dc:identifier>',
        f"<dc:title>{escape(title)}</dc:title>",
        "<dc:language>zh</dc:language>",
        f'<meta property="dcterms:modified">{modified}</meta>',
        f'<meta property="media:duration">{_clock(total)}</meta>',
        '<meta property="media:active-class">mo-active</meta>',
    ]
    if author:
        meta.insert(3, f"<dc:creator>{escape(author)}</dc:creator>")
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
    ]
    spine = []
    for i in range(len(chapters)):
        n = f"{i + 1:03d}"
        meta.append(
            f'<meta property="media:duration" refines="#smil{n}">{_clock(durations_ms[i])}</meta>'
        )
        manifest += [
            f'<item id="ch{n}" href="text/ch{n}.xhtml" '
            f'media-type="application/xhtml+xml" media-overlay="smil{n}"/>',
            f'<item id="audio{n}" href="audio/ch{n}.mp3" media-type="audio/mpeg"/>',
            f'<item id="smil{n}" href="overlays/ch{n}.smil" media-type="application/smil+xml"/>',
        ]
        spine.append(f'<itemref idref="ch{n}"/>')
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="pub-id" xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        "<metadata>\n" + "\n".join(meta) + "\n</metadata>\n"
        "<manifest>\n" + "\n".join(manifest) + "\n</manifest>\n"
        "<spine>\n" + "\n".join(spine) + "\n</spine>\n"
        "</package>\n"
    )


def _nav(chapters: list[ChapterSource]) -> str:
    items = "\n".join(
        f'<li><a href="text/ch{i + 1:03d}.xhtml">{escape(c.title)}</a></li>'
        for i, c in enumerate(chapters)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh">\n'
        "<head><title>目录</title></head>\n"
        '<body><nav epub:type="toc" id="toc"><h1>目录</h1><ol>\n'
        + items
        + "\n</ol></nav></body>\n</html>\n"
    )


_CONTAINER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
    '<rootfiles><rootfile full-path="EPUB/package.opf" '
    'media-type="application/oebps-package+xml"/></rootfiles>\n'
    "</container>\n"
)

_CSS = """.mo-active { background-color: #ffeb99; }
body { font-family: serif; line-height: 1.8; margin: 1.5em; }
h1 { font-size: 1.3em; }
p { margin: 0.6em 0; text-indent: 2em; }
"""


def build_epub3(
    chapters: list[ChapterSource],
    out_path: Path,
    *,
    title: str,
    author: str = "",
) -> Path:
    """章节 MP3+SRT → EPUB3 Media Overlays（文字高亮跟读）。"""
    if not chapters:
        raise ValueError("没有可打包的章节")
    parsed = [parse_srt(c.srt) for c in chapters]
    for c, entries in zip(chapters, parsed):
        if not entries:
            raise ValueError(f"章节字幕为空：{c.title}")
    durations = [entries[-1].end_ms for entries in parsed]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER, zipfile.ZIP_DEFLATED)
        z.writestr("EPUB/style.css", _CSS, zipfile.ZIP_DEFLATED)
        z.writestr("EPUB/nav.xhtml", _nav(chapters), zipfile.ZIP_DEFLATED)
        z.writestr(
            "EPUB/package.opf", _opf(title, author, chapters, durations), zipfile.ZIP_DEFLATED
        )
        for i, (c, entries) in enumerate(zip(chapters, parsed)):
            n = f"{i + 1:03d}"
            z.writestr(f"EPUB/text/ch{n}.xhtml", _xhtml(i + 1, c.title, entries), zipfile.ZIP_DEFLATED)
            z.writestr(f"EPUB/overlays/ch{n}.smil", _smil(i + 1, entries), zipfile.ZIP_DEFLATED)
            z.write(c.mp3, f"EPUB/audio/ch{n}.mp3", zipfile.ZIP_DEFLATED)
    return out_path