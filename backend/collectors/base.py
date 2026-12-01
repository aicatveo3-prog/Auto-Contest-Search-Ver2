from __future__ import annotations

import re
import time
import urllib.request
from abc import ABC, abstractmethod
from typing import List, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from backend.config import HTTP_HEADERS
from backend.models import RawContestItem


def clean_text(text: str, max_len: int = 3500) -> str:
    if not text:
        return ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    joined = "\n".join(lines)
    return joined[:max_len]


def extract_main_body_and_posters(html: str, base_url: str, selectors: Optional[List[str]] = None) -> Tuple[str, List[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "iframe", "header", "footer", "nav", "svg"]):
        tag.decompose()

    target = None
    for sel in (selectors or [
        ".board_view", ".view_cont", ".view_content", ".bbs_view",
        ".cont_area", ".detail_cont", ".article_body", "article", "main", "#content", "#contents",
    ]):
        found = soup.select_one(sel)
        if found and len(found.get_text(strip=True)) > 40:
            target = found
            break
    if target is None:
        target = soup.body or soup

    posters: List[str] = []
    for img in target.find_all("img", src=True):
        src = img.get("src", "").strip()
        if not src or src.startswith("data:"):
            continue
        low = src.lower()
        if any(skip in low for skip in ["icon", "logo", "btn_", "arrow", "blank", "bullet", "sns_", "share"]):
            continue
        full_src = urljoin(base_url, src)
        if full_src not in posters:
            posters.append(full_src)

    body = clean_text(target.get_text("\n", strip=True), max_len=3500)
    return body, posters[:3]


def fetch_html_urllib(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ctype = resp.headers.get("Content-Type", "")
        m = re.search(r"charset=([^\s;]+)", ctype, re.I)
        enc = m.group(1).strip("'\"") if m else "utf-8"
        try:
            return raw.decode(enc, errors="replace")
        except Exception:
            return raw.decode("utf-8", errors="replace")


class BaseCollector(ABC):
    source_id: str = ""
    source_name: str = ""
    category_hint: str = ""

    def __init__(self, delay_sec: float = 0.25):
        self.delay_sec = delay_sec
        self.session = requests.Session()
        self.session.headers.update(HTTP_HEADERS)

    def _sleep(self) -> None:
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)

    @abstractmethod
    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        raise NotImplementedError
