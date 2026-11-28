import posixpath
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

from lxml import etree

from ..tts.synth import prepare_segments
from .epub3 import _clock, parse_srt

_XHTML = "http://www.w3.org/1999/xhtml"
_OPF = "http://www.idpf.org/2007/opf"
_SMIL_NS = "http://www.w3.org/ns/SMIL"
_EPUB_NS = "http://www.idpf.org/2007/ops"
_BLOCK = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
    "li", "blockquote", "section", "article", "pre", "td", "figcaption",
}
_SKIP = {"script", "style", "head", "noscript"}
_QUOTES = "“”「」『』"
_INVISIBLE = "".join(chr(c) for c in (0x200B, 0x200C, 0x200D, 0xFEFF, 0x00AD))
_ACTIVE_CSS = ".mo-active { background-color: #ffeb99; }"
# 容忍未定义实体（&nbsp; 等）与不规范标记，避免整本 EPUB 因个别文档解析失败
_PARSER = etree.XMLParser(recover=True, resolve_entities=True, load_dtd=False, no_network=True)


@dataclass
class AugChapter:
    title: str
    mp3: Path
    srt: Path
    docs: list[str]
    segments: list[dict]


def _norm(s: str) -> str:
    for ch in _INVISIBLE + _QUOTES:
        s = s.replace(ch, "")
    return "".join(s.split())


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _leaf_entries(root):
    """按 cleaner.html_to_text 的遍历规则取不相交文本单元 (元素, 文本)。"""
    entries = []

    def direct_text(node):
        parts = [node.text or ""]
        for child in node:
            parts.append(child.tail or "")
        return "".join(parts)

    def walk(node):
        dt = _norm(direct_text(node))
        if dt:
            entries.append((node, dt))
        for child in node:
            ln = _local(child)
            if not ln or ln in _SKIP:
                continue
            if ln in _BLOCK and any(
                _local(d) in _BLOCK for d in child.iter() if d is not child
            ):
                walk(child)
            else:
                text = _norm("".join(child.itertext()))
                if text:
                    entries.append((child, text))

    body = root.find(f"{{{_XHTML}}}body")
    walk(body if body is not None else root)
    return entries


def _ensure_id(el, n: int) -> str:
    existing = el.get("id")
    if existing:
        return existing
    new = f"vd-s{n}"
    el.set("id", new)
    return new


def _opf_path(zin: zipfile.ZipFile) -> str:
    container = etree.fromstring(zin.read("META-INF/container.xml"), _PARSER)
    for rf in container.iter():
        if _local(rf) == "rootfile":
            return rf.get("full-path")
    raise ValueError("EPUB 缺少 container.xml rootfile")


def _resolve(opf_dir: str, href: str) -> str:
    return posixpath.normpath(posixpath.join(opf_dir, href))


def _attr(s: str) -> str:
    return _xml_escape(s, {'"': "&quot;"})


def _ensure_nav(opf, manifest, opf_dir, zin, new_files) -> None:
    """EPUB3 必需 nav 文档；EPUB2 原书从 NCX 目录生成（spine 兜底）。"""
    for item in manifest:
        if _local(item) == "item" and "nav" in (item.get("properties") or "").split():
            return
    entries: list[tuple[str, str]] = []
    ncx = next(
        (it for it in manifest if _local(it) == "item"
         and it.get("media-type") == "application/x-dtbncx+xml"),
        None,
    )
    if ncx is not None and ncx.get("href"):
        ncx_zip = _resolve(opf_dir, ncx.get("href"))
        try:
            tree = etree.fromstring(zin.read(ncx_zip), _PARSER)
        except KeyError:
            tree = None
        if tree is not None:
            ncx_dir = posixpath.dirname(ncx_zip)
            for np in tree.iter():
                if _local(np) != "navPoint":
                    continue
                src = next(
                    (c.get("src") for c in np.iter() if _local(c) == "content"), None
                )
                if not src:
                    continue
                label = next(
                    (t.text or "" for t in np.iter() if _local(t) == "text"), ""
                )
                href = posixpath.relpath(_resolve(ncx_dir, src), opf_dir)
                entries.append((label.strip() or href, href))
    if not entries:
        by_id = {it.get("id"): it for it in manifest if _local(it) == "item"}
        spine = opf.find(f"{{{_OPF}}}spine")
        if spine is not None:
            for ref in spine:
                it = by_id.get(ref.get("idref"))
                if it is not None and it.get("href"):
                    entries.append((it.get("href"), it.get("href")))
    if not entries:
        return
    items = "\n".join(
        f'<li><a href="{_attr(href)}">{_xml_escape(label)}</a></li>'
        for label, href in entries
    )
    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh">\n'
        "<head><title>目录</title></head>\n"
        '<body><nav epub:type="toc" id="toc"><h1>目录</h1><ol>\n'
        + items
        + "\n</ol></nav></body>\n</html>\n"
    )
    new_files[posixpath.join(opf_dir, "vd-nav.xhtml")] = nav.encode("utf-8")
    item = etree.SubElement(manifest, f"{{{_OPF}}}item")
    item.set("id", "vd-nav")
    item.set("href", "vd-nav.xhtml")
    item.set("media-type", "application/xhtml+xml")
    item.set("properties", "nav")


def augment_epub3(
    original: Path,
    chapters: list[AugChapter],
    out_path: Path,
    *,
    pronunciation: dict[str, str] | None = None,
) -> dict:
    """在原 EPUB 上注入音频+SMIL，保留封面/插图/样式。返回统计信息。"""
    if not chapters:
        raise ValueError("没有可注入的章节")
    with zipfile.ZipFile(original) as zin:
        return _augment(zin, chapters, out_path, pronunciation)


def _augment(zin, chapters, out_path, pronunciation) -> dict:
    opf_zip_path = _opf_path(zin)
    opf_dir = posixpath.dirname(opf_zip_path)
    opf = etree.fromstring(zin.read(opf_zip_path), _PARSER)
    manifest = opf.find(f"{{{_OPF}}}manifest")
    metadata = opf.find(f"{{{_OPF}}}metadata")
    items_by_zip = {}
    for item in manifest:
        if _local(item) == "item" and item.get("href"):
            items_by_zip[_resolve(opf_dir, item.get("href"))] = item

    # 原书可能是 EPUB2：必须升级 3.0，否则 media-overlay 属性构成非法混合体
    opf.set("version", "3.0")
    for meta in list(metadata):
        if _local(meta) == "meta" and meta.get("name") == "cover":
            for item in manifest:
                if _local(item) == "item" and item.get("id") == meta.get("content"):
                    props = (item.get("properties") or "").split()
                    if "cover-image" not in props:
                        item.set("properties", " ".join(props + ["cover-image"]))
            metadata.remove(meta)

    modified: dict[str, bytes] = {}
    new_files: dict[str, bytes] = {}
    doc_trees: dict[str, etree._Element] = {}
    total_ms = 0
    matched = unmatched = 0
    id_counter = 0

    # 同一 XHTML 可能包含多章：按文档分组，共用一份 SMIL。
    # 否则同一个 manifest item 的 media-overlay 会被后一章覆盖，前一章无法播放。
    groups: dict[str, list[tuple[int, AugChapter]]] = {}
    for chapter_no, ch in enumerate(chapters):
        key = ch.docs[0] if ch.docs else f"__no_doc_{chapter_no}"
        groups.setdefault(key, []).append((chapter_no, ch))

    for doc_key, group in groups.items():
        if not doc_key or doc_key.startswith("__no_doc_"):
            raise ValueError(f"「{group[0][1].title}」没有可注入的原文文档")
        if doc_key not in items_by_zip:
            raise ValueError(f"EPUB manifest 中找不到文档：{doc_key}")
        if doc_key not in doc_trees:
            doc_trees[doc_key] = etree.fromstring(zin.read(doc_key), _PARSER)

        entries = []
        stream_parts = []
        pos = 0
        for el, text in _leaf_entries(doc_trees[doc_key]):
            entries.append((el, doc_key, pos, pos + len(text)))
            stream_parts.append(text)
            pos += len(text)
        stream = "".join(stream_parts)

        group_n = f"{group[0][0] + 1:03d}"
        smil_zip = posixpath.join(opf_dir, "vd-overlays", f"ch{group_n}.smil")
        smil_dir = posixpath.dirname(smil_zip)
        pars = []
        group_ms = 0
        group_docs: set[str] = set()
        cursor = 0

        for chapter_no, ch in group:
            n = f"{chapter_no + 1:03d}"
            group_docs.update(ch.docs)
            srts = parse_srt(ch.srt)
            prepared = [seg for seg, _ in prepare_segments(ch.segments, pronunciation)]
            if len(prepared) != len(srts):
                raise ValueError(
                    f"「{ch.title}」字幕条数({len(srts)})与段数({len(prepared)})不一致，请重跑 synth"
                )
            audio_zip = posixpath.join(opf_dir, "vd-audio", f"ch{n}.mp3")
            new_files[audio_zip] = ch.mp3.read_bytes()

            for seg, srt in zip(prepared, srts):
                if seg is prepared[0] and seg["text"].strip() == ch.title.strip():
                    # 标题定位到本章自己的 h1/h2/h3，不能复用整个文档的第一个标题
                    title = _norm(seg["text"])
                    idx = stream.find(title, cursor) if title else -1
                    targets = []
                    if idx >= 0:
                        end = idx + len(title)
                        targets = [
                            el for el, _, s, e in entries
                            if s < end and e > idx and _local(el) in ("h1", "h2", "h3")
                        ]
                        if not targets:
                            targets = [el for el, _, s, e in entries if s < end and e > idx]
                        cursor = max(cursor, end)
                    if not targets:
                        targets = [
                            el for el, _, _, e in entries
                            if e > cursor and _local(el) in ("h1", "h2", "h3")
                        ][:1]
                else:
                    needle = _norm(seg["text"])
                    idx = stream.find(needle, cursor) if needle else -1
                    if idx < 0:
                        unmatched += 1
                        continue
                    end = idx + len(needle)
                    targets = [el for el, _, s, e in entries if s < end and e > idx]
                    cursor = end
                for ti, el in enumerate(targets):
                    id_counter += 1
                    frag = _attr(_ensure_id(el, id_counter))
                    doc = next(d for e, d, _, _ in entries if e is el)
                    href = _attr(posixpath.relpath(doc, smil_dir))
                    par = f'<par id="p{len(pars)}">\n<text src="{href}#{frag}"/>\n'
                    if ti == 0:
                        par += (
                            f'<audio src="{_attr(posixpath.relpath(audio_zip, smil_dir))}" '
                            f'clipBegin="{_clock(srt.start_ms)}" clipEnd="{_clock(srt.end_ms)}"/>\n'
                        )
                    # 跨元素长句音频只播一次，其余元素仅文本高亮，避免重复播放
                    pars.append(par + "</par>")
                matched += 1
            group_ms += srts[-1].end_ms

            audio_item = etree.SubElement(manifest, f"{{{_OPF}}}item")
            audio_item.set("id", f"vd-audio-{n}")
            audio_item.set("href", posixpath.relpath(audio_zip, opf_dir))
            audio_item.set("media-type", "audio/mpeg")

        if not pars:
            raise ValueError(f"「{group[0][1].title}」没有任何段能对齐到原文")
        body = doc_trees[doc_key].find(f"{{{_XHTML}}}body")
        id_counter += 1
        body_id = _ensure_id(body if body is not None else doc_trees[doc_key], id_counter)
        smil = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            f'<smil xmlns="{_SMIL_NS}" version="3.0" xmlns:epub="{_EPUB_NS}">\n'
            f'<body><seq id="seq{group_n}" epub:textref="{_attr(posixpath.relpath(doc_key, smil_dir))}#{_attr(body_id)}">\n'
            + "\n".join(pars)
            + "\n</seq></body>\n</smil>\n"
        )
        new_files[smil_zip] = smil.encode("utf-8")

        smil_item = etree.SubElement(manifest, f"{{{_OPF}}}item")
        smil_item.set("id", f"vd-smil-{group_n}")
        smil_item.set("href", posixpath.relpath(smil_zip, opf_dir))
        smil_item.set("media-type", "application/smil+xml")
        for doc in group_docs:
            item = items_by_zip.get(doc)
            if item is not None:
                item.set("media-overlay", f"vd-smil-{group_n}")
        total_ms += group_ms
        meta = etree.SubElement(metadata, f"{{{_OPF}}}meta")
        meta.set("property", "media:duration")
        meta.set("refines", f"#vd-smil-{group_n}")
        meta.text = _clock(group_ms)

    for meta in list(metadata):
        if _local(meta) == "meta" and meta.get("property") in (
            "media:duration", "media:active-class"
        ) and not meta.get("refines"):
            metadata.remove(meta)
    total_meta = etree.SubElement(metadata, f"{{{_OPF}}}meta")
    total_meta.set("property", "media:duration")
    total_meta.text = _clock(total_ms)
    active_meta = etree.SubElement(metadata, f"{{{_OPF}}}meta")
    active_meta.set("property", "media:active-class")
    active_meta.text = "mo-active"
    modified_meta = next(
        (m for m in metadata
         if _local(m) == "meta" and m.get("property") == "dcterms:modified"),
        None,
    )
    if modified_meta is None:
        modified_meta = etree.SubElement(metadata, f"{{{_OPF}}}meta")
        modified_meta.set("property", "dcterms:modified")
    modified_meta.text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _ensure_nav(opf, manifest, opf_dir, zin, new_files)

    for doc, tree in doc_trees.items():
        head = tree.find(f"{{{_XHTML}}}head")
        if head is not None:
            style = etree.SubElement(head, f"{{{_XHTML}}}style")
            style.set("type", "text/css")
            style.text = _ACTIVE_CSS
        modified[doc] = etree.tostring(tree, xml_declaration=True, encoding="utf-8")
    modified[opf_zip_path] = etree.tostring(opf, xml_declaration=True, encoding="utf-8")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w") as zout:
        zout.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for info in zin.infolist():
            if info.filename == "mimetype":
                continue
            data = modified.get(info.filename)
            if data is None:
                data = zin.read(info.filename)
            zout.writestr(info, data, compress_type=info.compress_type)
        for name, data in new_files.items():
            # MP3 不压缩存储，阅读器拖动进度更流畅
            zout.writestr(
                name, data,
                compress_type=zipfile.ZIP_STORED if name.endswith(".mp3")
                else zipfile.ZIP_DEFLATED,
            )
    return {"matched": matched, "unmatched": unmatched, "chapters": len(chapters)}