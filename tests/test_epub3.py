import re
import zipfile
from xml.etree import ElementTree as ET

import pytest

from voicedistinct.publish.epub3 import ChapterSource, build_epub3, parse_srt

NS_OPF = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
NS_SMIL = {"smil": "http://www.w3.org/ns/SMIL"}
NS_XHTML = {"x": "http://www.w3.org/1999/xhtml"}


def _chapter(tmp_path, name="第一章 相遇", srt=None):
    safe = re.sub(r'[\\/:*?"<>|]', "_", name)
    mp3 = tmp_path / f"{safe}.mp3"
    mp3.write_bytes(b"fake-mp3")
    srt_path = tmp_path / f"{safe}.srt"
    srt_path.write_text(
        srt if srt is not None else (
            f"1\n00:00:00,000 --> 00:00:02,000\n{name}\n\n"
            "2\n00:00:02,350 --> 00:00:05,000\n桐人：你好。\n\n"
            "3\n00:00:05,350 --> 00:00:09,500\n旁白第一段。\n第二行。\n"
        ),
        encoding="utf-8",
    )
    return ChapterSource(name, mp3, srt_path)


def test_mimetype_first_and_stored(tmp_path):
    out = build_epub3([_chapter(tmp_path)], tmp_path / "book.epub", title="书")
    with zipfile.ZipFile(out) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype"
        assert first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"
        assert "META-INF/container.xml" in z.namelist()


def test_opf_metadata_and_overlay_links(tmp_path):
    out = build_epub3(
        [_chapter(tmp_path), _chapter(tmp_path, "第二章 离别")],
        tmp_path / "book.epub", title="测试书", author="作者",
    )
    with zipfile.ZipFile(out) as z:
        opf = ET.fromstring(z.read("EPUB/package.opf"))
    assert opf.find("opf:metadata/dc:title", NS_OPF).text == "测试书"
    assert opf.find("opf:metadata/dc:creator", NS_OPF).text == "作者"
    durations = [
        m.text for m in opf.findall('opf:metadata/opf:meta[@property="media:duration"]', NS_OPF)
    ]
    assert "0:00:19.000" in durations  # 两章各 9.5s
    assert opf.find('opf:metadata/opf:meta[@property="media:active-class"]', NS_OPF).text == "mo-active"
    items = {i.get("id"): i for i in opf.findall("opf:manifest/opf:item", NS_OPF)}
    assert items["ch001"].get("media-overlay") == "smil001"
    assert items["audio001"].get("media-type") == "audio/mpeg"
    assert [r.get("idref") for r in opf.findall("opf:spine/opf:itemref", NS_OPF)] == ["ch001", "ch002"]


def test_smil_clips_match_srt_and_xhtml_ids(tmp_path):
    out = build_epub3([_chapter(tmp_path)], tmp_path / "book.epub", title="书")
    with zipfile.ZipFile(out) as z:
        smil = ET.fromstring(z.read("EPUB/overlays/ch001.smil"))
        xhtml = ET.fromstring(z.read("EPUB/text/ch001.xhtml"))
    pars = smil.findall(".//smil:par", NS_SMIL)
    assert len(pars) == 3
    audio = pars[1].find("smil:audio", NS_SMIL)
    assert audio.get("clipBegin") == "0:00:02.350"
    assert audio.get("clipEnd") == "0:00:05.000"
    assert audio.get("src") == "../audio/ch001.mp3"
    text_src = pars[1].find("smil:text", NS_SMIL).get("src")
    frag = text_src.split("#")[1]
    assert xhtml.find(f'.//x:p[@id="{frag}"]', NS_XHTML) is not None


def test_xhtml_title_heading_and_escaping(tmp_path):
    srt = (
        "1\n00:00:00,000 --> 00:00:01,000\n第一章 <相遇> & 测试\n\n"
        "2\n00:00:01,350 --> 00:00:03,000\n桐人：你好。\n"
    )
    out = build_epub3(
        [_chapter(tmp_path, "第一章 <相遇> & 测试", srt)], tmp_path / "book.epub", title="书"
    )
    with zipfile.ZipFile(out) as z:
        raw = z.read("EPUB/text/ch001.xhtml").decode("utf-8")
        xhtml = ET.fromstring(raw)
    assert "&lt;相遇&gt; &amp; 测试" in raw
    h1 = xhtml.find(".//x:h1", NS_XHTML)
    assert h1 is not None and h1.get("id") == "s0"
    assert xhtml.find('.//x:p[@id="s1"]', NS_XHTML).text == "桐人：你好。"


def test_multiline_entry_becomes_br(tmp_path):
    out = build_epub3([_chapter(tmp_path)], tmp_path / "book.epub", title="书")
    with zipfile.ZipFile(out) as z:
        xhtml = ET.fromstring(z.read("EPUB/text/ch001.xhtml"))
    p = xhtml.find('.//x:p[@id="s2"]', NS_XHTML)
    assert p.find("x:br", NS_XHTML) is not None


def test_nav_toc(tmp_path):
    out = build_epub3(
        [_chapter(tmp_path), _chapter(tmp_path, "第二章 离别")], tmp_path / "book.epub", title="书"
    )
    with zipfile.ZipFile(out) as z:
        nav = ET.fromstring(z.read("EPUB/nav.xhtml"))
    links = [a.get("href") for a in nav.findall(".//x:a", NS_XHTML)]
    assert links == ["text/ch001.xhtml", "text/ch002.xhtml"]


def test_parse_srt(tmp_path):
    c = _chapter(tmp_path)
    entries = parse_srt(c.srt)
    assert [e.start_ms for e in entries] == [0, 2350, 5350]
    assert entries[2].text == "旁白第一段。\n第二行。"


def test_empty_chapters_raises(tmp_path):
    with pytest.raises(ValueError):
        build_epub3([], tmp_path / "x.epub", title="t")


def test_empty_srt_raises(tmp_path):
    c = _chapter(tmp_path, srt="")
    with pytest.raises(ValueError):
        build_epub3([c], tmp_path / "x.epub", title="t")