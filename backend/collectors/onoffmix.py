from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class OnOffMixCollector(BaseCollector):
    source_id = "onoffmix"
    source_name = "온오프믹스 (OnOffMix)"
    category_hint = "AI/IT"
    ORIGIN = "https://onoffmix.com"

    def collect(self, max_items: int = 50, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        url_templates = [
            "https://onoffmix.com/event/main/?c=105&page={page}",
            "https://onoffmix.com/event/main/?s=%ED%95%B4%EC%BB%A4%ED%86%A4&page={page}",
        ]

        for tpl in url_templates:
            for page in range(1, 12):
                if len(items) >= max_items:
                    return items
                try:
                    resp = self.session.get(tpl.format(page=page), timeout=15)
                    if resp.status_code != 200:
                        break
                except Exception:
                    break

                soup = BeautifulSoup(resp.text, "html.parser")
                added = 0
                for a in soup.find_all("a", href=True):
                    href = a.get("href", "").strip()
                    m = re.match(r"^/event/(\d+)$", href)
                    if not m:
                        continue
                    ev_id = m.group(1)
                    if ev_id in seen:
                        continue

                    raw_txt = a.get_text(" ", strip=True)
                    if not raw_txt or len(raw_txt) < 6:
                        continue
                    parent = a.find_parent("article") or a.find_parent("li")
                    if parent and any("end" in cls.lower() or "close" in cls.lower() for cls in (parent.get("class") or [])):
                        continue

                    title_el = a.select_one(".title, h5, h4, .event_title")
                    title = title_el.get_text(" ", strip=True) if title_el else re.sub(r"^종료된 이벤트입니다\s*", "", raw_txt).strip()
                    title = re.sub(r"\s*(무료|유료)\s*공모전/대회/지원사업.*$", "", title).strip()
                    if len(title) < 4:
                        continue

                    seen.add(ev_id)
                    detail_url = urljoin(self.ORIGIN, href)
                    date_el = a.select_one(".date, .event_date")
                    period = date_el.get_text(" ", strip=True) if date_el else ""

                    body = f"제목: {title}\n목록정보: {raw_txt[:300]}"
                    posters: List[str] = []
                    if fetch_details:
                        try:
                            self._sleep()
                            dr = self.session.get(detail_url, timeout=12)
                            if dr.status_code == 200:
                                d_body, posters = extract_main_body_and_posters(
                                    dr.text, detail_url, [".event_detail", ".summary_area", ".content_wrapping", "#content", "main"]
                                )
                                if len(d_body) > 60:
                                    body = f"제목: {title}\n일정: {period}\n\n{d_body}"
                        except Exception:
                            pass

                    items.append(
                        RawContestItem(
                            source_id=self.source_id,
                            source_name=self.source_name,
                            external_id=ev_id,
                            raw_title=title[:150],
                            detail_url=detail_url,
                            organizer_hint="온오프믹스",
                            period_hint=period,
                            category_hint=self.category_hint,
                            raw_body=body[:3500],
                            poster_urls=posters,
                        )
                    )
                    added += 1
                    if len(items) >= max_items:
                        return items
                if added == 0:
                    break
        return items
