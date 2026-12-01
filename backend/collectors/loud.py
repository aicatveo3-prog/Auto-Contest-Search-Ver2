from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector
from backend.collectors.browser_helper import render_page_html
from backend.models import RawContestItem


class LoudCollector(BaseCollector):
    source_id = "loud"
    source_name = "라우드소싱 (Loudsourcing)"
    category_hint = "디자인"
    LIST_URL = "https://www.loud.kr/contest/list"
    ORIGIN = "https://www.loud.kr"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        html = render_page_html(self.LIST_URL, wait_selector="a[href*='/contest/view/']", wait_ms=3000, scroll=True)
        soup = BeautifulSoup(html, "html.parser")

        items: List[RawContestItem] = []
        seen = set()
        for a in soup.select("a[href*='/contest/view/']"):
            href = a.get("href", "").strip()
            m = re.search(r"/contest/view/(\d+)", href)
            if not m:
                continue
            cid = m.group(1)
            if cid in seen:
                continue

            card_txt = a.get_text(" | ", strip=True)
            if len(card_txt) < 10:
                continue
            seen.add(cid)

            parts = [p.strip() for p in card_txt.split("|") if p.strip()]
            # Extract title (usually the longest descriptive segment or bracketed org title)
            period = next((p for p in parts if "남음" in p or "D-" in p or "마감" in p), "")
            prize = next((p for p in parts if "상금" in p or "만원" in p), "")
            title = ""
            organizer = ""
            for p in parts:
                if p in (period, prize) or p in ("프리미엄", "골드", "실버", "브론즈", "1위 선정 보장", "공동 수상", "공공기관", "일반기업", "스타트업"):
                    continue
                if len(p) <= 10 and any(k in p for k in ["로고", "캐릭터", "패키지", "네이밍", "웹", "포스터", "제품", "영상", "AI"]):
                    continue
                if not title and len(p) >= 6:
                    title = p
                elif not organizer and len(p) >= 3 and p != title:
                    organizer = p
            if not title:
                title = card_txt[:80]

            detail_url = urljoin(self.ORIGIN, href)
            body = f"콘테스트명: {title}\n주최/의뢰: {organizer}\n남은기간: {period}\n상금: {prize}\n전체정보: {card_txt}"
            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=cid,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint=organizer[:60],
                    period_hint=period,
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                )
            )
            if len(items) >= max_items:
                break
        return items
