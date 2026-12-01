from __future__ import annotations

import re
from datetime import date, timedelta
from typing import List

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class ThinkYouCollector(BaseCollector):
    source_id = "thinkyou"
    source_name = "씽유 (Thinkyou)"
    category_hint = "종합"
    LIST_URL_TPL = "https://thinkyou.co.kr/contest/?page={page}&pagesize=45"

    def collect(self, max_items: int = 300, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()
        cutoff = (date.today() - timedelta(days=95)).isoformat()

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
            old_streak = 0

            for el in soup.select("a[href*='/contest/'], [onclick*='thinkyou.co.kr/contest/']"):
                target = (el.get("href") or "") + " " + (el.get("onclick") or "")
                m = re.search(r"/contest/(\d+)/?", target)
                if not m:
                    continue
                cid = m.group(1)
                if cid in seen:
                    continue

                row = el.find_parent("tr") or el.find_parent("li") or el
                raw_txt = row.get_text(" ", strip=True)
                if len(raw_txt) < 8:
                    continue
                seen.add(cid)

                m_per = re.search(r"(202\d[.\-]\d{2}[.\-]\d{2})\s*~\s*(202\d[.\-]\d{2}[.\-]\d{2})", raw_txt)
                period = ""
                if m_per:
                    s_dt = m_per.group(1).replace(".", "-")
                    e_dt = m_per.group(2).replace(".", "-")
                    period = f"{s_dt} ~ {e_dt}"
                    if e_dt < cutoff and s_dt < cutoff:
                        old_streak += 1
                        continue

                title = el.get_text(" ", strip=True)
                title = re.sub(r"202\d\.\d{2}\.\d{2}\s*~\s*202\d\.\d{2}\.\d{2}\s*\([^)]*\)\s*", "", title).strip()
                if len(title) < 4:
                    continue
                detail_url = f"https://thinkyou.co.kr/contest/{cid}/"

                body = f"제목: {title}\n기간: {period}\n목록정보: {raw_txt[:500]}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=10)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".contestView", ".view_cont", ".board_view", "#content", "main"]
                            )
                            if len(d_body) > 60:
                                body = f"기간: {period}\n\n{d_body}"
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
                        period_hint=period,
                        category_hint=self.category_hint,
                        raw_body=body[:3500],
                        poster_urls=posters,
                    )
                )
                added += 1
                if len(items) >= max_items:
                    break
            if added == 0 or old_streak >= 30:
                break
        return items
