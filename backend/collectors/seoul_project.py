from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector
from backend.collectors.browser_helper import render_page_html
from backend.models import RawContestItem


class SeoulProjectCollector(BaseCollector):
    source_id = "seoul_project"
    source_name = "서울시 PROJECT SEOUL"
    category_hint = "건축/공간"
    PAGE_URL = "https://project.seoul.go.kr/view/viewListCptt.do"
    ORIGIN = "https://project.seoul.go.kr"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        html = render_page_html(self.PAGE_URL, wait_selector="a[href*='viewDetailCptt']", wait_ms=3000, scroll=True)
        soup = BeautifulSoup(html, "html.parser")

        items: List[RawContestItem] = []
        seen = set()
        for a in soup.select("a[href*='viewDetailCptt']"):
            href = a.get("href", "").strip()
            m = re.search(r"cpttMstSeq=(\d+)", href)
            if not m:
                continue
            seq = m.group(1)
            if seq in seen:
                continue
            card_txt = a.get_text(" | ", strip=True)
            if len(card_txt) < 8:
                continue
            seen.add(seq)

            parts = [p.strip() for p in card_txt.split("|") if p.strip()]
            period = next((p for p in parts if "D-" in p or "~" in p), "")
            title = ""
            organizer = "서울특별시"
            for p in parts:
                if p in ("서울특별시", "S-Pool", "진행중", "예정", "심사", "결과", period):
                    continue
                if not title and len(p) >= 6:
                    title = p
                elif len(p) >= 3 and p != title:
                    organizer = p
            if not title:
                title = card_txt[:80]

            detail_url = urljoin(self.ORIGIN, href)
            img = a.find("img", src=True)
            posters = [urljoin(self.ORIGIN, img["src"])] if img and img.get("src") else []

            body = f"설계공모명: {title}\n주관기관: {organizer}\n상태/일정: {period}\n카드정보: {card_txt}"
            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=seq,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint=organizer[:60],
                    period_hint=period,
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                    poster_urls=posters,
                )
            )
            if len(items) >= max_items:
                break
        return items
