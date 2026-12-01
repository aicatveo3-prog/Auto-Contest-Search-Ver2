from __future__ import annotations

import re
from datetime import date, timedelta
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class ContestKoreaCollector(BaseCollector):
    source_id = "contestkorea"
    source_name = "콘테스트코리아 (ContestKorea)"
    category_hint = "종합"
    LIST_URL_TPL = "https://www.contestkorea.com/sub/list.php?int_gbn=1&page={page}"
    BASE_URL = "https://www.contestkorea.com/sub/"

    def collect(self, max_items: int = 400, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()
        cutoff_yyyymmdd = (date.today() - timedelta(days=95)).strftime("%Y%m%d")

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
            for a in soup.select("a[href*='view.php']"):
                href = a.get("href", "").strip()
                m = re.search(r"str_no=(\d+)", href)
                if not m:
                    continue
                sno = m.group(1)
                if sno in seen:
                    continue
                # str_no starts with YYYYMMDD registration date -> exact 3-month filter!
                if len(sno) >= 8 and sno[:8].isdigit() and sno[:8] < cutoff_yyyymmdd:
                    continue

                title = a.get_text(" ", strip=True)
                if len(title) < 6 or "[수상자 발표]" in title:
                    continue
                seen.add(sno)

                li = a.find_parent("li") or a.find_parent("tr")
                row_txt = li.get_text(" | ", strip=True) if li else title
                detail_url = urljoin(self.BASE_URL, href)

                body = f"제목: {title}\n목록정보: {row_txt[:400]}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".view_detail_area", ".view_cont", ".board_view", "#content"]
                            )
                            if len(d_body) > 60:
                                body = f"목록정보: {row_txt[:300]}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=sno,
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
