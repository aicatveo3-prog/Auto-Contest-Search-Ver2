from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class SeoulMediahubCollector(BaseCollector):
    source_id = "seoul_mediahub"
    source_name = "서울시 내 손안에 서울"
    category_hint = "지자체/영상/디자인/아이디어"
    LIST_URL = "https://mediahub.seoul.go.kr/competition/competitionList.do"
    ORIGIN = "https://mediahub.seoul.go.kr"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        resp = self.session.get(self.LIST_URL, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        items: List[RawContestItem] = []
        seen = set()
        for a in soup.select("a[href*='/gongmo/']"):
            href = a.get("href", "")
            m = re.search(r"/gongmo/(\d+)", href)
            if not m:
                continue
            gid = m.group(1)
            if gid in seen:
                continue
            seen.add(gid)

            text = a.get_text(" | ", strip=True)
            parts = [p.strip() for p in text.split("|") if p.strip()]
            title = parts[0] if parts else text
            period = next((p for p in parts if "~" in p), "")
            cat = parts[-1] if len(parts) >= 3 else self.category_hint
            detail_url = urljoin(self.ORIGIN, href)

            body = f"제목: {title}\n기간: {period}\n분야: {cat}\n요약: {text}"
            posters: List[str] = []
            if fetch_details:
                try:
                    self._sleep()
                    dr = self.session.get(detail_url, timeout=12)
                    if dr.status_code == 200:
                        d_body, posters = extract_main_body_and_posters(
                            dr.text, detail_url, [".view_content", ".competition_view", ".board_view", "#content", "main"]
                        )
                        if len(d_body) > 60:
                            body = f"기간: {period}\n분야: {cat}\n\n{d_body}"
                except Exception:
                    pass

            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=gid,
                    raw_title=title,
                    detail_url=detail_url,
                    organizer_hint="서울특별시",
                    period_hint=period,
                    category_hint=cat,
                    raw_body=body[:3500],
                    poster_urls=posters,
                )
            )
            if len(items) >= max_items:
                break
        return items
