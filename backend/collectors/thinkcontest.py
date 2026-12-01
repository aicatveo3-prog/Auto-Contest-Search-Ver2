from __future__ import annotations

import re
from typing import List

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class ThinkContestCollector(BaseCollector):
    source_id = "thinkcontest"
    source_name = "씽굿 (Thinkcontest)"
    category_hint = "종합"
    LIST_URL = "https://www.thinkcontest.com/thinkgood/user/contest/index.do"
    DETAIL_TPL = "https://www.thinkcontest.com/thinkgood/user/contest/view.do?contest_pk={pk}"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        resp = self.session.get(self.LIST_URL, timeout=15)
        resp.raise_for_status()

        pks = list(dict.fromkeys(re.findall(r"contest_pk=(\d+)", resp.text)))
        items: List[RawContestItem] = []

        for pk in pks:
            if len(items) >= max_items:
                break
            detail_url = self.DETAIL_TPL.format(pk=pk)
            title = ""
            body = ""
            posters: List[str] = []
            try:
                self._sleep()
                dr = self.session.get(detail_url, timeout=12)
                if dr.status_code != 200:
                    continue
                dsp = BeautifulSoup(dr.text, "html.parser")
                og_t = dsp.find("meta", {"property": "og:title"})
                h_el = dsp.select_one("h2, h3, .contest-title, .tit")
                title = (og_t.get("content") if og_t else "") or (h_el.get_text(" ", strip=True) if h_el else "")
                title = re.sub(r"\s*\|\s*씽굿.*$", "", title).strip()
                if not title or len(title) < 4:
                    continue
                d_body, posters = extract_main_body_and_posters(
                    dr.text, detail_url, [".contest-view", ".view-cont", ".board-view", "#contents", "main"]
                )
                body = f"제목: {title}\n\n{d_body}"
            except Exception:
                continue

            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=pk,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint="",
                    period_hint="",
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                    poster_urls=posters,
                )
            )
        return items
