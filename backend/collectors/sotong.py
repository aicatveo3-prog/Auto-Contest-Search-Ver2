from __future__ import annotations

import re
from datetime import date, timedelta
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.models import RawContestItem


class SotongCollector(BaseCollector):
    source_id = "sotong"
    source_name = "소통24 / 모두의 광장"
    category_hint = "정책/아이디어"
    PAGE_URL = "https://modu.go.kr/front/epilogue/epilogueNewListPage.do?pagetype=bbs&menu_id=527"
    AJAX_URL = "https://modu.go.kr/front/epilogue/epilogueNewList.do"
    ORIGIN = "https://modu.go.kr"

    def collect(self, max_items: int = 50, fetch_details: bool = True) -> List[RawContestItem]:
        r0 = self.session.get(self.PAGE_URL, timeout=15)
        r0.raise_for_status()
        s0 = BeautifulSoup(r0.text, "html.parser")
        csrf_meta = s0.find("meta", {"name": "_csrf"})
        csrf_hdr = s0.find("meta", {"name": "_csrf_header"})
        token = csrf_meta["content"] if csrf_meta else ""
        hdr_name = csrf_hdr["content"] if csrf_hdr else "X-CSRF-TOKEN"
        cutoff = (date.today() - timedelta(days=95)).isoformat()

        items: List[RawContestItem] = []
        seen = set()

        for page_idx in range(1, 16):
            if len(items) >= max_items:
                break
            rp = self.session.post(
                self.AJAX_URL,
                data={"menu_id": "527", "pagetype": "bbs", "pageIndex": str(page_idx), "miv_pageNo": str(page_idx)},
                headers={hdr_name: token, "X-Requested-With": "XMLHttpRequest", "Referer": self.PAGE_URL},
                timeout=15,
            )
            if rp.status_code != 200:
                break
            soup = BeautifulSoup(rp.text, "html.parser")
            cards = soup.select("li.thm_card")
            if not cards:
                break

            page_added = 0
            for li in cards:
                a = li.find("a", href=True)
                if not a:
                    continue
                href = a.get("href", "")
                m = re.search(r"bbs_id=([a-zA-Z0-9]+)", href)
                bbs_id = m.group(1) if m else href[-24:]
                if bbs_id in seen:
                    continue
                seen.add(bbs_id)

                card_text = li.get_text(" | ", strip=True)
                parts = [p.strip() for p in card_text.split("|") if p.strip()]
                period = next((p for p in parts if "~" in p and re.search(r"202\d", p)), "")
                # 3-month cutoff check
                dates = re.findall(r"202\d-\d{2}-\d{2}", period)
                if dates and max(dates) < cutoff:
                    continue

                title = ""
                organizer = ""
                for p in parts:
                    if p in ("진행 중", "마감", "예정") or p == period or p.startswith("공유"):
                        continue
                    if not title:
                        title = p
                    elif not organizer:
                        organizer = p
                if not title:
                    title = card_text[:80]

                detail_url = f"{self.ORIGIN}/front/epilogue/epilogueNewViewPage.do?menu_id=527&bbs_id={bbs_id}&pagetype=bbs"
                thumb = li.find("img", src=True)
                posters = [urljoin(self.ORIGIN, thumb["src"])] if thumb and thumb.get("src") else []

                body = f"제목: {title}\n주관: {organizer}\n기간: {period}\n카드요약: {card_text}"
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, d_posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".board_view", ".view_cont", ".epilogue_view", ".contents", "#contents"]
                            )
                            if len(d_body) > 60:
                                body = f"주관: {organizer}\n기간: {period}\n\n{d_body}"
                            for p_url in d_posters:
                                if p_url not in posters:
                                    posters.append(p_url)
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=bbs_id,
                        raw_title=title,
                        detail_url=detail_url,
                        organizer_hint=organizer,
                        period_hint=period,
                        category_hint=self.category_hint,
                        raw_body=body[:3500],
                        poster_urls=posters[:3],
                    )
                )
                page_added += 1
                if len(items) >= max_items:
                    break
            if page_added == 0:
                break
        return items
