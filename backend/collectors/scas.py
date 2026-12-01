from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class ScasCollector(BaseCollector):
    source_id = "scas"
    source_name = "서울문화예술지원시스템 (SCAS)"
    category_hint = "문학/예술"
    LIST_URL_TPL = "https://www.scas.kr/biz/list?page={page}"
    ORIGIN = "https://www.scas.kr"

    def collect(self, max_items: int = 35, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for page in range(1, 10):
            if len(items) >= max_items:
                break
            try:
                resp = self.session.get(self.LIST_URL_TPL.format(page=page), timeout=15)
                if resp.status_code != 200:
                    break
            except Exception:
                break
            soup = BeautifulSoup(resp.text, "html.parser")
            added = 0
            for a in soup.select("a[href*='/biz/detail/']"):
                href = a.get("href", "").strip()
                m = re.search(r"/biz/detail/(\d+)", href)
                if not m:
                    continue
                bid = m.group(1)
                if bid in seen:
                    continue
                seen.add(bid)

                card_text = a.get_text(" | ", strip=True)
                title_el = a.select_one("h3, h4, .tit, .title, strong")
                title = title_el.get_text(" ", strip=True) if title_el else card_text.split("|")[0].strip()
                period = next((p.strip() for p in card_text.split("|") if "~" in p or "D-" in p), "")
                detail_url = urljoin(self.ORIGIN, href)

                body = f"제목: {title}\n목록정보: {card_text}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".biz_view", ".board_view", ".view_cont", "main", "#contents"]
                            )
                            if len(d_body) > 60:
                                body = f"목록정보: {card_text}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=bid,
                        raw_title=title[:150],
                        detail_url=detail_url,
                        organizer_hint="서울문화재단",
                        period_hint=period,
                        category_hint=self.category_hint,
                        raw_body=body[:3500],
                        poster_urls=posters,
                    )
                )
                added += 1
                if len(items) >= max_items:
                    break
            if added == 0:
                break
        return items
