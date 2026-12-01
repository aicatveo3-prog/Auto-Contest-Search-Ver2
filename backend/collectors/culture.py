from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class CultureCollector(BaseCollector):
    source_id = "culture"
    source_name = "문화포털"
    category_hint = "문화/예술/콘텐츠"
    LIST_URL_TPL = "https://www.culture.go.kr/portal/cltBnf/cltSup/list.do?menuNo=200104&pageIndex={page}"
    ORIGIN = "https://www.culture.go.kr"

    def collect(self, max_items: int = 120, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for page in range(1, 15):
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
            for a in soup.select("a[href*='cltSup/view.do'], a[href*='rcrtSn=']"):
                href = a.get("href", "")
                m = re.search(r"rcrtSn=(\d+)", href)
                if not m:
                    continue
                rcrt_sn = m.group(1)
                txt = a.get_text(" ", strip=True)
                if len(txt) < 6 or rcrt_sn in seen:
                    continue
                seen.add(rcrt_sn)

                parent = a.find_parent("li") or a.find_parent("tr") or a.find_parent("div")
                card_txt = parent.get_text(" | ", strip=True) if parent else txt
                detail_url = urljoin(self.ORIGIN, href)

                body = f"제목: {txt}\n목록정보: {card_txt[:600]}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=10)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".view_cont", ".board_view", ".sub_content", "#contents", "main"]
                            )
                            if len(d_body) > 60:
                                body = f"목록정보: {card_txt[:300]}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=rcrt_sn,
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
