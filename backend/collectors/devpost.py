from __future__ import annotations

import re
from typing import List

from backend.collectors.base import BaseCollector
from backend.models import RawContestItem


class DevpostCollector(BaseCollector):
    source_id = "devpost"
    source_name = "데브포스트 (Devpost)"
    category_hint = "AI/IT"
    API_URL = "https://devpost.com/api/hackathons"

    def collect(self, max_items: int = 50, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for order_by in ("prize-amount", "recently-added"):
            for page in range(1, 12):
                if len(items) >= max_items:
                    return items
                try:
                    resp = self.session.get(
                        self.API_URL,
                        params={"status[]": "open", "order_by": order_by, "page": page},
                        timeout=15,
                    )
                    if resp.status_code != 200:
                        break
                    hackathons = resp.json().get("hackathons") or []
                    if not hackathons:
                        break
                except Exception:
                    break

                for h in hackathons:
                    hid = str(h.get("id") or "").strip()
                    title = str(h.get("title") or "").strip()
                    url = str(h.get("url") or "").strip()
                    if not hid or not title or not url or hid in seen:
                        continue
                    seen.add(hid)

                    org = str(h.get("organization_name") or "Devpost").strip()
                    period = str(h.get("submission_period_dates") or "").strip()
                    time_left = str(h.get("time_left_to_submission") or "").strip()
                    loc = (h.get("displayed_location") or {}).get("location") or "Online"
                    prize_raw = re.sub(r"<[^>]+>", "", str(h.get("prize_amount") or "")).strip()
                    themes = [t.get("name", "") for t in (h.get("themes") or []) if isinstance(t, dict)]
                    thumb = str(h.get("thumbnail_url") or "").strip()
                    if thumb.startswith("//"):
                        thumb = "https:" + thumb

                    body = "\n".join(filter(None, [
                        f"Hackathon Title: {title}",
                        f"Organizer: {org}",
                        f"Location: {loc}",
                        f"Submission Period: {period} ({time_left})",
                        f"Prize Pool: {prize_raw}",
                        f"Themes: {', '.join(themes)}" if themes else "",
                        f"Registrations: {h.get('registrations_count', 0)}",
                        f"Invite Only: {h.get('invite_only', False)}",
                    ]))
                    items.append(
                        RawContestItem(
                            source_id=self.source_id,
                            source_name=self.source_name,
                            external_id=hid,
                            raw_title=title,
                            detail_url=url,
                            organizer_hint=org,
                            period_hint=period,
                            category_hint=self.category_hint,
                            raw_body=body[:3500],
                            poster_urls=[thumb] if thumb else [],
                        )
                    )
                    if len(items) >= max_items:
                        return items
                self._sleep()
        return items
