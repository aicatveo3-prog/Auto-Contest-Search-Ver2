from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class EventUsCollector(BaseCollector):
    source_id = "eventus"
    source_name = "이벤터스 (Event-us)"
    category_hint = "AI/IT"
    ORIGIN = "https://event-us.kr"
    SEARCH_URLS = [
        "https://event-us.kr/search?q=%ED%95%B4%EC%BB%A4%ED%86%A4",
        "https://event-us.kr/search?q=%EA%B3%B5%EB%AA%A8%EC%A0%84",
        "https://event-us.kr/search?q=AI+%EA%B2%BD%EC%A7%84%EB%8C%80%ED%9A%8C",
    ]

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        candidate_urls: List[str] = []
        seen_ids = set()

        for su in self.SEARCH_URLS:
            try:
                r = self.session.get(su, timeout=15)
                if r.status_code != 200:
                    continue
                matches = re.findall(r"(?:https://event-us\.kr)?(/[a-zA-Z0-9_\-]+/event/(\d+))", r.text)
                for path, ev_id in matches:
                    if ev_id in seen_ids or "/dev/event/" in path:
                        continue
                    seen_ids.add(ev_id)
                    candidate_urls.append((ev_id, urljoin(self.ORIGIN, path)))
            except Exception:
                continue

        items: List[RawContestItem] = []
        for ev_id, detail_url in candidate_urls:
            if len(items) >= max_items:
                break
            try:
                self._sleep()
                dr = self.session.get(detail_url, timeout=12)
                if dr.status_code != 200:
                    continue
                soup = BeautifulSoup(dr.text, "html.parser")
                og_title = soup.find("meta", {"property": "og:title"})
                og_desc = soup.find("meta", {"property": "og:description"})
                og_img = soup.find("meta", {"property": "og:image"})

                title = (og_title.get("content") if og_title else "") or (soup.title.get_text(strip=True) if soup.title else "")
                title = re.sub(r"\s*-\s*이벤터스\s*$", "", title).strip()
                if not title or len(title) < 4:
                    continue

                desc = og_desc.get("content", "").strip() if og_desc else ""
                d_body, posters = extract_main_body_and_posters(
                    dr.text, detail_url, [".event_info", ".event-detail", ".detail_content", "#content", "main"]
                )
                if og_img and og_img.get("content"):
                    img_url = urljoin(detail_url, og_img["content"])
                    if img_url not in posters:
                        posters.insert(0, img_url)

                body = f"제목: {title}\n요약: {desc}\n\n{d_body}"
                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=ev_id,
                        raw_title=title[:150],
                        detail_url=detail_url,
                        organizer_hint="이벤터스",
                        period_hint="",
                        category_hint=self.category_hint,
                        raw_body=body[:3500],
                        poster_urls=posters[:2],
                    )
                )
            except Exception:
                continue
        return items
