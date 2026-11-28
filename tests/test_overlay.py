import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from voicedistinct.publish.overlay import AugChapter, augment_epub3

NS_OPF = {"opf": "http://www.idpf.org/2007/opf"}
NS_SMIL = {"s": "http://www.w3.org/ns/SMIL"}
NS_X = {"x": "http://www.w3.org/1999/xhtml"}

_CH1 = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>第一章</title><link rel="stylesheet" href="../style.css"/></head>
<body>
<h1>第一章 相遇</h1>
<p>开场叙述。</p>
<p>桐人说：“你好。”</p>
<p>“你也好。”亚丝娜回答。</p>
<p><img src="../cover.jpg" alt="插图"/></p>
</body>
</html>
"""

_OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">
<metadata>
<dc:identifier id="pub-id" xmlns:dc="http://purl.org/dc/elements/1.1/">urn:uuid:x</dc:identifier>
<dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">测试书</dc:title>
<dc:language xmlns:dc="http://purl.org/dc/elements/1.1/">zh</dc:language>
<meta property="dcterms:modified">2020-01-01T00:00:00Z</meta>
</metadata>
<manifest>
<item id="ch1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/>
<item id="cover" href="cover.jpg" media-type="image/jpeg"/>
<item id="css" href="style.css" media-type="text/css"/>
</manifest>
<spine><itemref idref="ch1"/></spine>
</package>
"""

_CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""

_SRT = (
    "1\n00:00:00,000 --> 00:00:01,000\n第一章 相遇\n\n"
    "2\n00:00:01,350 --> 00:00:02,500\n开场叙述。\n\n"
    "3\n00:00:02,850 --> 00:00:04,000\n桐人：你好。\n\n"
    "4\n00:00:04,350 --> 00:00:05,500\n亚丝娜：你也好。\n\n"
    "5\n00:00:05,850 --> 00:00:07,000\n亚丝娜回答。\n"
)


def _segments():
    return [
        {"index": -1, "kind": "narration", "text": "第一章 相遇", "speaker": "旁白", "instruct": ""},
        {"index": 0, "kind": "narration", "text": "开场叙述。", "speaker": "旁白", "instruct": ""},
        {"index": 1, "kind": "narration", "text": "桐人说：", "speaker": "旁白", "instruct": ""},
        {"index": 2, "kind": "dialogue", "text": "你好。", "speaker": "桐人", "instruct": ""},
        {"index": 3, "kind": "dialogue", "text": "你也好。", "speaker": "亚丝娜", "instruct": ""},
        {"index": 4, "kind": "narration", "text": "亚丝娜回答。", "speaker": "旁白", "instruct": ""},
    ]


@pytest.fixture
def fixture(tmp_path):
    src = tmp_path / "original.epub"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OEBPS/content.opf", _OPF)
        z.writestr("OEBPS/Text/ch1.xhtml", _CH1)
        z.writestr("OEBPS/cover.jpg", b"fake-jpeg-bytes")
        z.writestr("OEBPS/style.css", "body{}")
    mp3 = tmp_path / "ch.mp3"
    mp3.write_bytes(b"fake-mp3")
    srt = tmp_path / "ch.srt"
    srt.write_text(_SRT, encoding="utf-8")
    ch = AugChapter("第一章 相遇", mp3, srt, ["OEBPS/Text/ch1.xhtml"], _segments())
    return src, ch, tmp_path


def test_cover_and_images_preserved(fixture):
    src, ch, tmp_path = fixture
    out = tmp_path / "aug.epub"
    stats = augment_epub3(src, [ch], out)
    assert stats == {"matched": 5, "unmatched": 0, "chapters": 1}
    with zipfile.ZipFile(out) as z:
        assert z.read("OEBPS/cover.jpg") == b"fake-jpeg-bytes"
        assert z.read("OEBPS/style.css") == b"body{}"
        doc = z.read("OEBPS/Text/ch1.xhtml").decode("utf-8")
        assert '<img src="../cover.jpg"' in doc
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED


def test_smil_alignment_and_shared_element(fixture):
    src, ch, tmp_path = fixture
    out = tmp_path / "aug.epub"
    augment_epub3(src, [ch], out)
    with zipfile.ZipFile(out) as z:
        smil = ET.fromstring(z.read("OEBPS/vd-overlays/ch001.smil"))
        doc = ET.fromstring(z.read("OEBPS/Text/ch1.xhtml"))
    pars = smil.findall(".//s:par", NS_SMIL)
    assert len(pars) == 5
    a = pars[2].find("s:audio", NS_SMIL)
    assert a.get("clipBegin") == "0:00:02.850"
    assert a.get("src") == "../vd-audio/ch001.mp3"
    # 标题映射到 h1
    title_frag = pars[0].find("s:text", NS_SMIL).get("src").split("#")[1]
    assert doc.find(f'.//x:h1[@id="{title_frag}"]', NS_X) is not None
    # “你也好。”与“亚丝娜回答。”同段 → 两个 par 指向同一元素
    frag3 = pars[3].find("s:text", NS_SMIL).get("src").split("#")[1]
    frag4 = pars[4].find("s:text", NS_SMIL).get("src").split("#")[1]
    assert frag3 == frag4
    assert pars[3].find("s:text", NS_SMIL).get("src").startswith("../Text/ch1.xhtml#")


def test_opf_wired(fixture):
    src, ch, tmp_path = fixture
    out = tmp_path / "aug.epub"
    augment_epub3(src, [ch], out)
    with zipfile.ZipFile(out) as z:
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        doc = z.read("OEBPS/Text/ch1.xhtml").decode("utf-8")
    items = {i.get("id"): i for i in opf.findall("opf:manifest/opf:item", NS_OPF)}
    assert items["ch1"].get("media-overlay") == "vd-smil-001"
    assert items["vd-audio-001"].get("href") == "vd-audio/ch001.mp3"
    assert items["vd-smil-001"].get("media-type") == "application/smil+xml"
    metas = opf.findall("opf:metadata/opf:meta", NS_OPF)
    durations = [m.text for m in metas if m.get("property") == "media:duration" and not m.get("refines")]
    assert durations == ["0:00:07.000"]
    assert any(m.get("property") == "media:active-class" and m.text == "mo-active" for m in metas)
    assert ".mo-active" in doc


def test_srt_segment_count_mismatch_raises(fixture):
    src, ch, tmp_path = fixture
    ch.srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n只有一条\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不一致"):
        augment_epub3(src, [ch], tmp_path / "aug.epub")


def test_unmatched_segment_counted(fixture):
    src, ch, tmp_path = fixture
    ch.segments[1]["text"] = "原文里不存在的句子。"
    out = tmp_path / "aug.epub"
    stats = augment_epub3(src, [ch], out)
    assert stats["unmatched"] == 1
    assert stats["matched"] == 4
    assert out.exists()


_OPF2 = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="pub-id">
<metadata>
<dc:identifier id="pub-id" xmlns:dc="http://purl.org/dc/elements/1.1/">urn:uuid:x</dc:identifier>
<dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">测试书</dc:title>
<dc:language xmlns:dc="http://purl.org/dc/elements/1.1/">zh</dc:language>
<meta name="cover" content="cover"/>
</metadata>
<manifest>
<item id="ch1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/>
<item id="cover" href="cover.jpg" media-type="image/jpeg"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
</manifest>
<spine toc="ncx"><itemref idref="ch1"/></spine>
</package>
"""

_NCX = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<navMap><navPoint id="n1"><navLabel><text>第一章 相遇</text></navLabel>
<content src="Text/ch1.xhtml"/></navPoint></navMap>
</ncx>
"""


def test_epub2_upgraded_to_epub3(tmp_path):
    src = tmp_path / "original2.epub"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OEBPS/content.opf", _OPF2)
        z.writestr("OEBPS/toc.ncx", _NCX)
        z.writestr("OEBPS/Text/ch1.xhtml", _CH1)
        z.writestr("OEBPS/cover.jpg", b"fake-jpeg-bytes")
    mp3 = tmp_path / "ch.mp3"
    mp3.write_bytes(b"fake-mp3")
    srt = tmp_path / "ch.srt"
    srt.write_text(_SRT, encoding="utf-8")
    ch = AugChapter("第一章 相遇", mp3, srt, ["OEBPS/Text/ch1.xhtml"], _segments())
    out = tmp_path / "aug.epub"
    augment_epub3(src, [ch], out)
    with zipfile.ZipFile(out) as z:
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        assert opf.get("version") == "3.0"
        metas = opf.findall("opf:metadata/opf:meta", NS_OPF)
        assert any(m.get("property") == "dcterms:modified" and m.text for m in metas)
        assert not any(m.get("name") == "cover" for m in metas)
        items = {i.get("id"): i for i in opf.findall("opf:manifest/opf:item", NS_OPF)}
        assert items["cover"].get("properties") == "cover-image"
        assert items["vd-nav"].get("properties") == "nav"
        nav = z.read("OEBPS/vd-nav.xhtml").decode("utf-8")
        assert "第一章 相遇" in nav
        assert 'href="Text/ch1.xhtml"' in nav
        assert z.getinfo("OEBPS/vd-audio/ch001.mp3").compress_type == zipfile.ZIP_STORED


def test_cross_element_segment_audio_once(tmp_path):
    doc = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head>'
        "<body><p>前半句，</p><p>后半句。</p></body></html>"
    )
    src = tmp_path / "original.epub"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OEBPS/content.opf", _OPF)
        z.writestr("OEBPS/Text/ch1.xhtml", doc)
    mp3 = tmp_path / "ch.mp3"
    mp3.write_bytes(b"fake-mp3")
    srt = tmp_path / "ch.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n桐人：前半句，后半句。\n", encoding="utf-8")
    ch = AugChapter(
        "章", mp3, srt, ["OEBPS/Text/ch1.xhtml"],
        [{"index": 0, "kind": "dialogue", "text": "前半句，后半句。",
          "speaker": "桐人", "instruct": ""}],
    )
    out = tmp_path / "aug.epub"
    stats = augment_epub3(src, [ch], out)
    assert stats["matched"] == 1
    with zipfile.ZipFile(out) as z:
        smil = ET.fromstring(z.read("OEBPS/vd-overlays/ch001.smil"))
    pars = smil.findall(".//s:par", NS_SMIL)
    assert len(pars) == 2
    assert pars[0].find("s:audio", NS_SMIL) is not None
    assert pars[1].find("s:audio", NS_SMIL) is None


def test_multi_chapter_single_xhtml_shares_one_overlay(tmp_path):
    doc = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>两章</title></head>
<body>
<h1>第一章 相遇</h1>
<p>第一章正文。</p>
<p>重复台词。</p>
<h2>第二章 离别</h2>
<p>第二章正文。</p>
<p>重复台词。</p>
</body>
</html>
"""
    src = tmp_path / "original.epub"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OEBPS/content.opf", _OPF)
        z.writestr("OEBPS/Text/ch1.xhtml", doc)

    def make(name, title, speaker):
        mp3 = tmp_path / f"{name}.mp3"
        mp3.write_bytes(b"fake-mp3")
        srt = tmp_path / f"{name}.srt"
        srt.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n" + title + "\n\n"
            "2\n00:00:01,350 --> 00:00:02,500\n" + title[0:3] + "正文。\n\n"
            "3\n00:00:02,850 --> 00:00:03,000\n重复台词。\n",
            encoding="utf-8",
        )
        segs = [
            {"index": -1, "kind": "narration", "text": title,
             "speaker": "旁白", "instruct": ""},
            {"index": 0, "kind": "narration", "text": title[0:3] + "正文。",
             "speaker": "旁白", "instruct": ""},
            {"index": 1, "kind": "dialogue", "text": "重复台词。",
             "speaker": speaker, "instruct": ""},
        ]
        return AugChapter(title, mp3, srt, ["OEBPS/Text/ch1.xhtml"], segs)

    ch1 = make("a", "第一章 相遇", "桐人")
    ch2 = make("b", "第二章 离别", "亚丝娜")
    out = tmp_path / "aug.epub"
    stats = augment_epub3(src, [ch1, ch2], out)
    assert stats == {"matched": 6, "unmatched": 0, "chapters": 2}
    with zipfile.ZipFile(out) as z:
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        smil = ET.fromstring(z.read("OEBPS/vd-overlays/ch001.smil"))
        doc_tree = ET.fromstring(z.read("OEBPS/Text/ch1.xhtml"))
    items = {i.get("id"): i for i in opf.findall("opf:manifest/opf:item", NS_OPF)}
    # 同一文档只能挂一个 media-overlay，两章共用一份 SMIL
    assert items["ch1"].get("media-overlay") == "vd-smil-001"
    assert "vd-smil-002" not in items
    pars = smil.findall(".//s:par", NS_SMIL)
    assert len(pars) == 6
    audio = [p.find("s:audio", NS_SMIL).get("src") for p in pars if p.find("s:audio", NS_SMIL) is not None]
    assert audio == ["../vd-audio/ch001.mp3"] * 3 + ["../vd-audio/ch002.mp3"] * 3
    # 两条“重复台词。”必须分别指向第一、第二段，不能都落在第一段
    frags = [p.find("s:text", NS_SMIL).get("src").split("#")[1] for p in pars]
    assert frags[2] != frags[5]
    ps = doc_tree.findall(".//x:p", NS_X)
    assert frags[2] == ps[1].get("id")
    assert frags[5] == ps[3].get("id")
    durations = [
        m.text for m in opf.findall("opf:metadata/opf:meta", NS_OPF)
        if m.get("property") == "media:duration" and not m.get("refines")
    ]
    assert durations == ["0:00:06.000"]


def test_attr_escapes_xml():
    from voicedistinct.publish.overlay import _attr

    assert _attr('a&b"c') == "a&amp;b&quot;c"