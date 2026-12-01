from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class KoccaCollector(BaseCollector):
    source_id = "kocca"
    source_name = "한국콘텐츠진흥원 (KOCCA)"
    category_hint = "콘텐츠/게임/영상/스토리"
    URLS = [
        "https://www.kocca.kr/kocca/pims/list.do?menuNo=204104",
        "https://www.kocca.kr/kocca/bbs/list/B0000204.do?categorys=2&subcate=50&cateCode=0&menuNo=204897",
    ]
    ORIGIN = "https://www.kocca.kr"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for list_url in self.URLS:
            if len(items) >= max_items:
                break
            try:
                resp = self.session.get(list_url, timeout=15)
                if resp.status_code != 200:
                    continue
            except Exception:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            for tr in soup.select("table tbody tr"):
                a = tr.find("a", href=True)
                if not a:
                    continue
                href = a.get("href", "")
                if not href or href.startswith("javascript"):
                    continue
                title = a.get_text(" ", strip=True)
                if len(title) < 4:
                    continue

                m = re.search(r"(?:intcNo|nttId)=([A-Za-z0-9]+)", href)
                ext_id = m.group(1) if m else re.sub(r"\W+", "", href)[-20:]
                if ext_id in seen:
                    continue
                seen.add(ext_id)

                cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                period = next((c for c in cells if "~" in c), "")
                detail_url = urljoin(self.ORIGIN, href)

                body = f"제목: {title}\n목록정보: {' | '.join(cells)}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".board_view", ".view_cont", ".bd_view", "#content"]
                            )
                            if len(d_body) > 60:
                                body = f"목록정보: {' | '.join(cells)}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=ext_id,
                        raw_title=title,
                        detail_url=detail_url,
                        organizer_hint="한국콘텐츠진흥원",
                        period_hint=period,
                        category_hint=self.category_hint,
                        raw_body=body[:3500],
                        poster_urls=posters,
                    )
                )
                if len(items) >= max_items:
                    break
        return items
