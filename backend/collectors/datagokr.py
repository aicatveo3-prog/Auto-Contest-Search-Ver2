from __future__ import annotations

import re
from typing import List

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class DataGoKrCollector(BaseCollector):
    source_id = "datagokr"
    source_name = "공공데이터포털"
    category_hint = "공공데이터/AI/개발"
    LIST_URL = "https://www.data.go.kr/bbs/ntc/selectNoticeListView.do"
    DETAIL_URL_TPL = "https://www.data.go.kr/bbs/ntc/selectNoticeView.do?nttId={ntt_id}"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        resp = self.session.get(self.LIST_URL, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        items: List[RawContestItem] = []
        seen = set()
        for tr in soup.select("table tbody tr"):
            a = tr.find("a")
            if not a:
                continue
            href = a.get("href", "") + " " + a.get("onclick", "")
            m = re.search(r"fn_view\(['\"]([^'\"]+)['\"]", href)
            if not m:
                continue
            ntt_id = m.group(1)
            if ntt_id in seen:
                continue
            seen.add(ntt_id)

            title = a.get_text(" ", strip=True)
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            # Pre-filter obvious system maintenance notices, keep contests/hackathons/challenges/surveys for DeepSeek
            if any(skip in title for skip in ["80포트", "점검 안내", "시스템 점검", "작업 안내"]):
                continue

            date_str = next((c for c in cells if re.match(r"202\d-\d{2}-\d{2}", c)), "")
            detail_url = self.DETAIL_URL_TPL.format(ntt_id=ntt_id)

            body = f"제목: {title}\n등록일: {date_str}\n목록정보: {' | '.join(cells)}"
            posters: List[str] = []
            if fetch_details:
                try:
                    self._sleep()
                    dr = self.session.get(detail_url, timeout=12)
                    if dr.status_code == 200:
                        d_body, posters = extract_main_body_and_posters(
                            dr.text, detail_url, [".board-view", ".view-cont", ".cont", "#contents", "main"]
                        )
                        if len(d_body) > 60:
                            body = f"등록일: {date_str}\n\n{d_body}"
                except Exception:
                    pass

            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=ntt_id,
                    raw_title=title,
                    detail_url=detail_url,
                    organizer_hint="행정안전부/공공데이터포털",
                    period_hint=date_str,
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                    poster_urls=posters,
                )
            )
            if len(items) >= max_items:
                break
        return items
