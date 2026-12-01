from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class LinkareerCollector(BaseCollector):
    source_id = "linkareer"
    source_name = "링커리어 (Linkareer)"
    category_hint = "종합"
    LIST_URL_TPL = "https://linkareer.com/list/contest?page={page}"
    ORIGIN = "https://linkareer.com"

    def collect(self, max_items: int = 350, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for page in range(1, 22):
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
            for a in soup.select("a[href*='/activity/']"):
                href = a.get("href", "").strip()
                m = re.search(r"/activity/(\d+)", href)
                if not m:
                    continue
                aid = m.group(1)
                if aid in seen:
                    continue

                card = a.find_parent("div")
                txt = a.get_text(" ", strip=True)
                txt = re.sub(r"^(추천|인기|마감임박|NEW)\s*", "", txt).strip()
                if len(txt) < 5:
                    continue
                seen.add(aid)

                card_text = card.get_text(" | ", strip=True) if card else txt
                detail_url = urljoin(self.ORIGIN, href)
                body = f"제목: {txt}\n목록정보: {card_text[:400]}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, ["article", "main", ".activity-detail", "#__next"]
                            )
                            if len(d_body) > 60:
                                body = f"목록정보: {card_text[:300]}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=aid,
                        raw_title=txt[:150],
                        detail_url=detail_url,
                        organizer_hint="",
                        period_hint="",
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
