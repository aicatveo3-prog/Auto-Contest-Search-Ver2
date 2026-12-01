from __future__ import annotations

import io
import os
import re
import struct
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

from backend.config import HTTP_HEADERS

_ROBOTS_CACHE: Dict[str, Optional[RobotFileParser]] = {}
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024  # 15MB safety limit per file


def can_fetch_url(url: str, user_agent: str = "*") -> bool:
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in _ROBOTS_CACHE:
        rp = RobotFileParser()
        try:
            r = requests.get(f"{origin}/robots.txt", headers=HTTP_HEADERS, timeout=6)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
                _ROBOTS_CACHE[origin] = rp
            else:
                _ROBOTS_CACHE[origin] = None
        except Exception:
            _ROBOTS_CACHE[origin] = None
    rp = _ROBOTS_CACHE[origin]
    if rp is None:
        return True
    try:
        return rp.can_fetch(user_agent, url)
    except Exception:
        return True


def extract_text_from_pdf(data: bytes, render_if_scanned: bool = True) -> Tuple[str, List[str]]:
    """Extract text from PDF via PyMuPDF (fallback pypdf). If scanned, render first 2 pages to PNGs."""
    text_parts: List[str] = []
    rendered_images: List[str] = []
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(stream=data, filetype="pdf")
        for i, page in enumerate(doc):
            if i >= 25:  # up to 25 pages
                break
            t = page.get_text("text").strip()
            if t:
                text_parts.append(f"[Page {i + 1}]\n{t}")

        joined = "\n\n".join(text_parts).strip()
        # Scanned PDF fallback: render first 2 pages as images for DeepSeek V4.1 multimodal
        if render_if_scanned and len(joined) < 150 and len(doc) > 0:
            for i in range(min(2, len(doc))):
                pix = doc[i].get_pixmap(dpi=140)
                with tempfile.NamedTemporaryFile(suffix=f"_p{i+1}.png", prefix="pdf_scan_", delete=False) as tf:
                    pix.save(tf.name)
                    rendered_images.append(tf.name)
        doc.close()
        return joined[:30000], rendered_images
    except Exception:
        pass

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        for i, page in enumerate(reader.pages[:25]):
            t = (page.extract_text() or "").strip()
            if t:
                text_parts.append(f"[Page {i + 1}]\n{t}")
        return "\n\n".join(text_parts)[:30000], rendered_images
    except Exception:
        return "", rendered_images


def extract_text_from_hwpx(data: bytes) -> str:
    """Extract full text & table cells from modern Korean .hwpx (ZIP + XML)."""
    lines: List[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            sections = sorted(
                [n for n in zf.namelist() if re.match(r"Contents/section\d+\.xml$", n, re.I)]
            )
            for sec in sections:
                xml_bytes = zf.read(sec)
                root = ET.fromstring(xml_bytes)
                # Walk paragraphs (<hp:p>) to keep line breaks & table structure readable
                for elem in root.iter():
                    tag = elem.tag.split("}")[-1]
                    if tag == "p":
                        p_texts = []
                        for sub in elem.iter():
                            if sub.tag.split("}")[-1] == "t" and sub.text:
                                p_texts.append(sub.text)
                        line = "".join(p_texts).strip()
                        if line:
                            lines.append(line)
    except Exception:
        pass
    return "\n".join(lines)[:30000]


def _decode_hwp_section(stream_bytes: bytes, compressed: bool) -> str:
    raw = zlib.decompress(stream_bytes, -15) if compressed else stream_bytes
    out: List[str] = []
    pos = 0
    size = len(raw)
    while pos + 4 <= size:
        header = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        tag_id = header & 0x3FF
        rec_len = (header >> 20) & 0xFFF
        if rec_len == 0xFFF:
            if pos + 4 > size:
                break
            rec_len = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
        if pos + rec_len > size:
            break
        rec_data = raw[pos : pos + rec_len]
        pos += rec_len

        # Tag 67 = HWPTAG_PARA_TEXT
        if tag_id == 67:
            chars: List[str] = []
            i = 0
            n = len(rec_data)
            while i + 2 <= n:
                code = struct.unpack_from("<H", rec_data, i)[0]
                i += 2
                # Extended control characters consume 14 additional bytes (7 uint16)
                if code in (1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23):
                    i += 12
                elif code in (0, 4, 5, 6, 7, 8, 9, 10, 13, 19, 20, 24, 25, 26, 27, 28, 29, 30, 31):
                    if code == 9:
                        chars.append("\t")
                    elif code in (10, 13):
                        chars.append("\n")
                else:
                    chars.append(chr(code))
            txt = "".join(chars).strip()
            if txt:
                out.append(txt)
    return "\n".join(out)


def extract_text_from_hwp(data: bytes) -> str:
    """Extract text from legacy Korean binary .hwp (OLE/CFB) using olefile + zlib."""
    try:
        import olefile

        ole = olefile.OleFileIO(io.BytesIO(data))
        try:
            header_data = ole.openstream("FileHeader").read()
            flags = struct.unpack_from("<I", header_data, 36)[0] if len(header_data) >= 40 else 1
            compressed = bool(flags & 1)
            encrypted = bool(flags & 2)
            if encrypted:
                return ""

            sections = sorted(
                [e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText" and e[1].startswith("Section")],
                key=lambda x: int(re.sub(r"\D", "", x[1]) or "0"),
            )
            texts: List[str] = []
            for sec in sections:
                try:
                    t = _decode_hwp_section(ole.openstream(sec).read(), compressed)
                    if t:
                        texts.append(t)
                except Exception:
                    continue

            full = "\n\n".join(texts).strip()
            if full:
                return full[:30000]

            # Fallback: PrvText preview stream
            if ole.exists("PrvText"):
                prv = ole.openstream("PrvText").read().decode("utf-16le", errors="ignore").strip()
                return prv[:30000]
        finally:
            ole.close()
    except Exception:
        pass
    return ""


def extract_text_from_docx(data: bytes) -> str:
    try:
        import docx

        d = docx.Document(io.BytesIO(data))
        parts: List[str] = [p.text.strip() for p in d.paragraphs if p.text.strip()]
        for tbl in d.tables:
            for row in tbl.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        return "\n".join(parts)[:30000]
    except Exception:
        return ""


def extract_text_from_xlsx(data: bytes) -> str:
    try:
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        lines: List[str] = []
        for sheet in wb.worksheets[:4]:
            lines.append(f"[Sheet: {sheet.title}]")
            for idx, row in enumerate(sheet.iter_rows(values_only=True)):
                if idx >= 120:
                    break
                vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if vals:
                    lines.append(" | ".join(vals))
        wb.close()
        return "\n".join(lines)[:20000]
    except Exception:
        return ""


def parse_document_bytes(filename: str, data: bytes) -> Tuple[str, List[str]]:
    """
    Universal parser for Korean contest attachments:
    .pdf, .hwpx, .hwp, .docx, .xlsx, .txt, .zip, and image files (.jpg/.png/.webp).
    Returns (extracted_text, list_of_temp_image_paths_for_multimodal).
    """
    ext = Path(filename).suffix.lower()
    # Sniff magic bytes if filename lacks extension
    if not ext:
        if data[:4] == b"%PDF":
            ext = ".pdf"
        elif data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            ext = ".hwp"
        elif data[:2] == b"PK":
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    names = zf.namelist()
                    if any("Contents/section" in n for n in names):
                        ext = ".hwpx"
                    elif any("word/document.xml" in n for n in names):
                        ext = ".docx"
                    elif any("xl/workbook.xml" in n for n in names):
                        ext = ".xlsx"
                    else:
                        ext = ".zip"
            except Exception:
                ext = ".zip"
        elif data[:3] == b"\xff\xd8\xff":
            ext = ".jpg"
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            ext = ".png"

    if ext == ".pdf":
        return extract_text_from_pdf(data)
    if ext == ".hwpx":
        return extract_text_from_hwpx(data), []
    if ext == ".hwp":
        return extract_text_from_hwp(data), []
    if ext == ".docx":
        return extract_text_from_docx(data), []
    if ext == ".xlsx":
        return extract_text_from_xlsx(data), []
    if ext in (".txt", ".md", ".csv"):
        for enc in ("utf-8", "cp949", "euc-kr"):
            try:
                return data.decode(enc)[:30000], []
            except Exception:
                continue
        return data.decode("utf-8", errors="replace")[:30000], []
    if ext in (".jpg", ".jpeg", ".png", ".webp"):
        with tempfile.NamedTemporaryFile(suffix=ext, prefix="contest_img_", delete=False) as tf:
            tf.write(data)
            return "", [tf.name]
    if ext == ".zip":
        texts: List[str] = []
        imgs: List[str] = []
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                entries = [n for n in zf.namelist() if not n.endswith("/")]
                entries.sort(key=_attachment_priority, reverse=True)
                for name in entries[:3]:
                    try:
                        # Fix Korean zip filename encoding (CP949)
                        try:
                            disp = name.encode("cp437").decode("cp949")
                        except Exception:
                            disp = name
                        sub_data = zf.read(name)
                        if len(sub_data) > MAX_DOWNLOAD_BYTES:
                            continue
                        t, sub_imgs = parse_document_bytes(disp, sub_data)
                        if t:
                            texts.append(f"[압축내 파일: {disp}]\n{t}")
                        imgs.extend(sub_imgs)
                    except Exception:
                        continue
        except Exception:
            pass
        return "\n\n".join(texts)[:30000], imgs[:2]
    return "", []


def _attachment_priority(name: str) -> int:
    low = name.lower()
    score = 0
    if any(k in low for k in ["공고", "요강", "안내", "개요", "계획", "모집", "가이드", "브로슈어", "포스터"]):
        score += 30
    if any(k in low for k in ["양식", "서식", "신청서", "동의서", "서약서", "체크리스트"]):
        score -= 10
    if low.endswith(".pdf"):
        score += 12
    elif low.endswith(".hwpx"):
        score += 10
    elif low.endswith(".hwp"):
        score += 8
    elif low.endswith(".docx"):
        score += 8
    elif low.endswith(".zip"):
        score += 5
    return score


def _filename_from_cd(cd: str, fallback: str = "") -> str:
    if cd:
        m = re.search(r"filename\*=UTF-8''([^;\s]+)", cd, re.I)
        if m:
            return unquote(m.group(1)).replace("+", " ")
        m2 = re.search(r'filename="?([^";\r\n]+)"?', cd, re.I)
        if m2:
            raw = m2.group(1).strip()
            if "%" in raw:
                return unquote(raw).replace("+", " ")
            try:
                return raw.encode("latin-1").decode("utf-8")
            except Exception:
                try:
                    return raw.encode("latin-1").decode("cp949")
                except Exception:
                    return unquote(raw)
    return unquote(fallback) if "%" in fallback else fallback


def discover_attachments_from_html(html: str, detail_url: str) -> Tuple[List[Dict[str, str]], List[str]]:
    soup = BeautifulSoup(html, "html.parser")
    attachments: List[Dict[str, str]] = []
    seen_urls = set()

    for a in soup.find_all("a"):
        href = (a.get("href") or "").strip()
        onclick = (a.get("onclick") or "").strip()
        txt = a.get_text(" ", strip=True)
        combo = f"{href} {onclick} {txt}".lower()

        if any(skip in combo for skip in ["qrdownload", "webwatch", "javascript:void(0)"]):
            if not any(ext in combo for ext in [".pdf", ".hwp", ".hwpx", ".docx", ".zip"]):
                continue

        is_att = any(
            k in combo
            for k in [
                ".pdf", ".hwp", ".hwpx", ".docx", ".xlsx", ".zip",
                "filedown", "downloadfile", "filedownload", "atchfileid", "attachno",
            ]
        )
        if not is_att:
            continue

        # Build direct download URL if available
        dl_url = ""
        if href and not href.startswith(("#", "javascript")):
            dl_url = urljoin(detail_url, href)

        # Look for nearby filename label when button text is just "다운로드"
        name = txt
        if not name or name in ("다운로드", "첨부파일", "바로보기", "파일받기"):
            parent = a.find_parent(["li", "tr", "div", "p"])
            if parent:
                ptxt = parent.get_text(" ", strip=True)
                m_fn = re.search(r"([^\s/|]+\.(?:pdf|hwpx|hwp|docx|xlsx|zip|jpg|png))", ptxt, re.I)
                if m_fn:
                    name = m_fn.group(1)
                else:
                    name = ptxt[:80]

        if dl_url and dl_url not in seen_urls:
            seen_urls.add(dl_url)
            attachments.append({
                "name": name[:120] or "첨부파일",
                "url": dl_url,
                "allowed_by_robots": can_fetch_url(dl_url),
            })

    # Poster images
    posters: List[str] = []
    for img in soup.find_all("img", src=True):
        src = img["src"].strip()
        if not src or src.startswith("data:"):
            continue
        low = src.lower()
        if any(skip in low for skip in ["icon", "ico_", "logo", "btn_", "arrow", "loading", "banner_s", "common/", "header_", "footer_", "slogan", "ci.png", "limit.png", "aout.png"]):
            continue
        if any(good in low for good in ["upload", "gongmo", "getimage", "board", "attach", "editor", "file"]):
            full = urljoin(detail_url, src)
            if full not in posters:
                posters.append(full)

    attachments.sort(key=lambda x: _attachment_priority(x["name"]), reverse=True)
    return attachments[:8], posters[:2]


def fetch_and_extract_contest_docs(
    detail_url: str,
    max_docs: int = 2,
    include_poster: bool = True,
) -> Dict[str, Any]:
    """
    Fetches the detail page, discovers attachments & posters, respects robots.txt,
    downloads allowed attachments, and extracts full text + poster image paths.
    """
    sess = requests.Session()
    sess.headers.update(HTTP_HEADERS)
    result: Dict[str, Any] = {
        "page_text": "",
        "attachments": [],
        "extracted_docs": [],
        "temp_images": [],
        "skipped_by_robots": [],
    }

    resp = sess.get(detail_url, timeout=15)
    resp.raise_for_status()
    html = resp.text

    # Clean page text
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "svg"]):
        tag.decompose()
    result["page_text"] = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))[:12000]

    attachments, posters = discover_attachments_from_html(html, detail_url)
    result["attachments"] = attachments

    fetched_cnt = 0
    for att in attachments:
        if fetched_cnt >= max_docs:
            break
        if not att.get("allowed_by_robots", True):
            result["skipped_by_robots"].append(att["name"])
            continue
        try:
            r = sess.get(att["url"], headers={"Referer": detail_url}, timeout=20, stream=True)
            if r.status_code != 200:
                continue
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                continue
            chunks = []
            total = 0
            for ch in r.iter_content(chunk_size=65536):
                total += len(ch)
                if total > MAX_DOWNLOAD_BYTES:
                    chunks = []
                    break
                chunks.append(ch)
            if not chunks:
                continue
            raw_bytes = b"".join(chunks)
            fname = _filename_from_cd(r.headers.get("Content-Disposition", ""), att["name"])
            text, imgs = parse_document_bytes(fname, raw_bytes)
            att["parsed"] = bool(text or imgs)
            if text:
                result["extracted_docs"].append({"name": fname, "text": text})
                fetched_cnt += 1
            if imgs:
                result["temp_images"].extend(imgs[:2])
                if not text:
                    fetched_cnt += 1
        except Exception:
            continue

    # Download up to 1 poster image for multimodal DeepSeek analysis
    if include_poster and posters:
        for p_url in posters[:1]:
            if not can_fetch_url(p_url):
                continue
            try:
                rp = sess.get(p_url, headers={"Referer": detail_url}, timeout=12)
                if rp.status_code == 200 and len(rp.content) > 5000 and len(rp.content) < MAX_DOWNLOAD_BYTES:
                    ctype = (rp.headers.get("Content-Type") or "").lower()
                    if "image" in ctype or p_url.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                        ext = ".png" if "png" in ctype else ".jpg"
                        with tempfile.NamedTemporaryFile(suffix=ext, prefix="poster_", delete=False) as tf:
                            tf.write(rp.content)
                            result["temp_images"].append(tf.name)
            except Exception:
                continue

    return result
