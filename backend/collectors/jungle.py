from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class JungleCollector(BaseCollector):
    source_id = "jungle"
    source_name = "디자인정글 (Design Jungle)"
    category_hint = "디자인"
    LIST_URL_TPL = "https://www.jungle.co.kr/contest?page={page}"
    ORIGIN = "https://www.jungle.co.kr"

    def collect(self, max_items: int = 45, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for page in range(1, 12):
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
            for a in soup.select("a[href*='/contest/']"):
                href = a.get("href", "").strip()
                m = re.search(r"/contest/(\d+)", href)
                if not m:
                    continue
                cid = m.group(1)
                if cid in seen:
                    continue

                card = a.find_parent("li") or a.find_parent("div")
                card_text = card.get_text(" | ", strip=True) if card else a.get_text(" ", strip=True)
                title_el = card.select_one(".title, h3, h4, strong, .tit") if card else None
                title = title_el.get_text(" ", strip=True) if title_el else a.get_text(" ", strip=True)
                if not title or len(title) < 3:
                    continue
                seen.add(cid)

                detail_url = urljoin(self.ORIGIN, href)
                body = f"제목: {title}\n목록정보: {card_text[:400]}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            dsp = BeautifulSoup(dr.text, "html.parser")
                            og_t = dsp.find("meta", {"property": "og:title"})
                            if og_t and og_t.get("content") and len(og_t["content"].strip()) > len(title):
                                title = re.sub(r"\s*[-|]\s*디자인정글.*$", "", og_t["content"]).strip()
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".contest_view", ".view_cont", ".board_view", "#content", "main"]
                            )
                            if len(d_body) > 60:
                                body = f"제목: {title}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=cid,
                        raw_title=title[:150],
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
