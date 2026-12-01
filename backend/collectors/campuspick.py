from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class CampusPickCollector(BaseCollector):
    source_id = "campuspick"
    source_name = "캠퍼스픽 (CampusPick)"
    category_hint = "종합"
    LIST_URL = "https://www.campuspick.com/contest"
    ORIGIN = "https://www.campuspick.com"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        resp = self.session.get(self.LIST_URL, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        items: List[RawContestItem] = []
        seen = set()
        for a in soup.select("a[href*='/contest/view?id=']"):
            href = a.get("href", "").strip()
            m = re.search(r"id=(\d+)", href)
            if not m:
                continue
            cid = m.group(1)
            if cid in seen:
                continue
            seen.add(cid)

            h2 = a.select_one("h2, h3, .title")
            org_el = a.select_one(".company, .organizer, p")
            title = h2.get_text(" ", strip=True) if h2 else a.get_text(" ", strip=True)
            org = org_el.get_text(" ", strip=True) if org_el else ""
            full_card = a.get_text(" | ", strip=True)
            detail_url = urljoin(self.ORIGIN, href)

            body = f"제목: {title}\n주최: {org}\n카드정보: {full_card}"
            posters: List[str] = []
            if fetch_details:
                try:
                    self._sleep()
                    dr = self.session.get(detail_url, timeout=12)
                    if dr.status_code == 200:
                        d_body, posters = extract_main_body_and_posters(
                            dr.text, detail_url, [".section", "article", "main", "#container"]
                        )
                        if len(d_body) > 60:
                            body = f"주최: {org}\n카드정보: {full_card}\n\n{d_body}"
                except Exception:
                    pass

            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=cid,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint=org,
                    period_hint="",
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                    poster_urls=posters,
                )
            )
            if len(items) >= max_items:
                break
        return items
