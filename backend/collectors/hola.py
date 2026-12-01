from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, clean_text
from backend.models import RawContestItem


class HolaCollector(BaseCollector):
    source_id = "hola"
    source_name = "홀라 (Hola!)"
    category_hint = "AI/IT"
    API_URL = "https://api.holaworld.io/api/events"

    def collect(self, max_items: int = 60, fetch_details: bool = True) -> List[RawContestItem]:
        rows: List[Dict[str, Any]] = []
        cutoff = (date.today() - timedelta(days=95)).isoformat()

        for ev_type in ("contest", "hackathon", None):
            for page in range(1, 10):
                params: Dict[str, Any] = {"page": page, "limit": 30}
                if ev_type:
                    params["eventType"] = ev_type
                try:
                    resp = self.session.get(self.API_URL, params=params, timeout=15)
                    if resp.status_code != 200:
                        break
                    data = resp.json()
                    if isinstance(data, dict):
                        data = data.get("data") or data.get("events") or []
                    if not isinstance(data, list) or not data:
                        break
                    rows.extend(r for r in data if isinstance(r, dict))
                except Exception:
                    break

        def _priority(r: Dict[str, Any]) -> int:
            score = 0
            if not r.get("isClosed") and not r.get("_closed"):
                score += 20
            et = str(r.get("eventType") or "").lower()
            tit = str(r.get("title") or "").lower()
            if et in ("contest", "hackathon", "competition") or any(k in tit for k in ["공모전", "해커톤", "경진대회", "챌린지", "대회"]):
                score += 30
            return score

        rows.sort(key=_priority, reverse=True)

        items: List[RawContestItem] = []
        seen = set()
        for row in rows:
            eid = str(row.get("_id") or row.get("id") or "").strip()
            title = str(row.get("title") or "").strip()
            if not eid or not title or eid in seen or row.get("isDeleted"):
                continue

            created = str(row.get("createdAt") or "")[:10]
            app_end = str(row.get("applicationEndDate") or row.get("endDate") or "")[:10]
            # Filter to recent 3 months or still open
            if created and created < cutoff and app_end and app_end < cutoff:
                continue

            # Pre-filter non-contest general conferences unless title mentions contest/hackathon
            et = str(row.get("eventType") or "").lower()
            if et not in ("contest", "hackathon", "competition") and not any(k in title for k in ["공모", "해커톤", "경진", "대회", "챌린지", "모집"]):
                continue

            seen.add(eid)
            official_link = str(row.get("link") or "").strip()
            detail_url = official_link if official_link.startswith("http") else f"https://holaworld.io/hola-it/{eid}"
            raw_html = str(row.get("content") or row.get("description") or "")
            soup = BeautifulSoup(raw_html, "html.parser")
            posters = [img["src"] for img in soup.find_all("img", src=True) if img["src"].startswith("http")]
            thumb = str(row.get("imageUrl") or row.get("smallImageUrl") or "").strip()
            if thumb.startswith("http") and thumb not in posters:
                posters.insert(0, thumb)

            text_body = clean_text(soup.get_text("\n", strip=True), max_len=3000)
            app_start = str(row.get("applicationStartDate") or row.get("startDate") or "")[:10]
            period = f"{app_start} ~ {app_end}".strip(" ~")
            org = str(row.get("organization") or "Hola IT").strip()
            positions = ", ".join(row.get("targetPositions") or [])

            body = "\n".join(filter(None, [
                f"제목: {title}",
                f"유형: {et}" if et else "",
                f"주최/기관: {org}",
                f"접수/행사 기간: {period}" if period else "",
                f"대상 직군: {positions}" if positions else "",
                f"장소/방식: {row.get('onlineOrOffline', '')} {row.get('place', '')}".strip(),
                f"공식 신청 링크: {official_link}" if official_link else "",
                text_body,
            ]))
            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=eid,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint=org,
                    period_hint=period,
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                    poster_urls=posters[:2],
                )
            )
            if len(items) >= max_items:
                break
        return items
