from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class WevityCollector(BaseCollector):
    source_id = "wevity"
    source_name = "위비티 (Wevity)"
    category_hint = "종합"
    LIST_URL_TPL = "https://www.wevity.com/?c=find&s=1&gub=1&gp={page}"
    ORIGIN = "https://www.wevity.com/"

    def collect(self, max_items: int = 450, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for page in range(1, 38):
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
            old_count = 0
            for li in soup.select("ul.list li"):
                a = li.select_one(".tit a[href*='ix='], a[href*='ix=']")
                if not a:
                    continue
                href = a.get("href", "").strip()
                m = re.search(r"ix=(\d+)", href)
                if not m:
                    continue
                ix = m.group(1)
                if ix in seen:
                    continue
                day_el = li.select_one(".day")
                period = day_el.get_text(" ", strip=True) if day_el else ""
                m_past = re.search(r"D\+(\d+)", period)
                if m_past and int(m_past.group(1)) > 95:
                    old_count += 1
                    continue
                seen.add(ix)

                tit_clone = BeautifulSoup(str(a), "html.parser")
                for sp in tit_clone.select("span"):
                    sp.decompose()
                title = tit_clone.get_text(" ", strip=True) or a.get_text(" ", strip=True)

                org_el = li.select_one(".organ")
                cat_el = li.select_one(".sub-tit")
                organizer = org_el.get_text(" ", strip=True) if org_el else ""
                cat = cat_el.get_text(" ", strip=True) if cat_el else self.category_hint
                detail_url = urljoin(self.ORIGIN, href)

                body = f"제목: {title}\n주최: {organizer}\n마감: {period}\n{cat}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".contest-detail", ".cd-area", ".comm-desc", "#viewContents", ".view-cont"]
                            )
                            if len(d_body) > 60:
                                body = f"주최: {organizer}\n마감: {period}\n{cat}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=ix,
                        raw_title=title[:150],
                        detail_url=detail_url,
                        organizer_hint=organizer,
                        period_hint=period,
                        category_hint=cat[:60],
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
