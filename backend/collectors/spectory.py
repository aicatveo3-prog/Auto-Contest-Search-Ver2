from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector
from backend.collectors.browser_helper import render_page_html
from backend.models import RawContestItem


class SpectoryCollector(BaseCollector):
    source_id = "spectory"
    source_name = "스펙토리 (Spectory)"
    category_hint = "종합"
    LIST_URL = "https://www.spectory.net/contest/lists?filter=contest"
    ORIGIN = "https://www.spectory.net"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        html = render_page_html(
            self.LIST_URL,
            wait_selector="a.open-popup-content[data-uid]",
            wait_ms=3000,
            scroll=True,
        )
        soup = BeautifulSoup(html, "html.parser")

        items: List[RawContestItem] = []
        seen = set()
        # Prefer main list cards first, then carousel slides
        anchors = soup.select(".list-results a.open-popup-content[data-uid], a.open-popup-content[data-uid]")
        for a in anchors:
            uid = (a.get("data-uid") or "").strip()
            if not uid or uid in seen:
                continue

            card_txt = a.get_text(" | ", strip=True)
            card_txt = re.sub(r"\s+", " ", card_txt).strip()
            if len(card_txt) < 12:
                continue
            seen.add(uid)

            title_el = a.select_one("h4, h5.font-weight-bold:not(.text-danger), .title, .subject, strong")
            parts = [p.strip() for p in card_txt.split("|") if p.strip()]
            period = next((p for p in parts if "D-" in p or "~" in p), "")
            title = title_el.get_text(" ", strip=True) if title_el else ""
            if not title or title in ("마감임박", "접수중", "접수예정", "공모전"):
                for p in parts:
                    if p in ("공모전", "대외활동", "끌올됨", "마감임박", "접수중", "접수예정", period):
                        continue
                    if len(p) >= 8 and not p.startswith("("):
                        title = p
                        break
            if not title:
                title = card_txt[:80]

            img = a.find("img", src=True)
            posters = [urljoin(self.ORIGIN, img["src"])] if img and img.get("src") else []
            detail_url = f"{self.ORIGIN}/contest/lists?filter=contest&uid={uid}"

            body = f"제목: {title}\n일정/상태: {period}\n카드정보: {card_txt}"
            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=uid,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint="스펙토리",
                    period_hint=period,
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                    poster_urls=posters,
                )
            )
            if len(items) >= max_items:
                break
        return items
