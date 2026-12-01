from __future__ import annotations

import re
from datetime import date, timedelta
from typing import List

from backend.collectors.base import BaseCollector
from backend.models import RawContestItem


class DaconCollector(BaseCollector):
    source_id = "dacon"
    source_name = "데이콘 (DACON) / DAKER"
    category_hint = "AI/IT"
    DACON_API = "https://app.dacon.io/api/v1/competition/list"
    DAKER_SITEMAP = "https://daker.ai/sitemap.xml"

    def collect(self, max_items: int = 50, fetch_details: bool = True) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()
        cutoff = (date.today() - timedelta(days=95)).isoformat()

        # 1) DACON Official Competition List API (paginated by offset, filtered to recent 3 months or ongoing)
        for offset in range(0, 80, 20):
            if len(items) >= max_items:
                break
            try:
                resp = self.session.get(
                    self.DACON_API,
                    params={"offset": offset, "limit": 20, "sort": "latest"},
                    timeout=15,
                )
                if resp.status_code != 200:
                    break
                rows = resp.json().get("data") or []
                if not rows:
                    break
                for row in rows:
                    cid = str(row.get("cpt_id") or "").strip()
                    name = str(row.get("name") or "").strip()
                    if not cid or not name or cid in seen or row.get("practice") == 1:
                        continue
                    start = str(row.get("period_start") or "")[:10]
                    end = str(row.get("period_end") or "")[:10]
                    # Keep ongoing or within recent 3 months
                    if row.get("on_going") != 1 and end and end < cutoff and start and start < cutoff:
                        continue
                    seen.add(cid)

                    period = f"{start} ~ {end}".strip(" ~")
                    prize = str(row.get("prize_info") or row.get("prize") or "").strip()
                    kw = str(row.get("keyword") or "").strip()
                    sponsor = str(row.get("sponsor") or "데이콘 (DACON)").strip()
                    detail_url = f"https://dacon.io/competitions/official/{cid}/overview/description"

                    body = "\n".join(filter(None, [
                        f"대회명: {name}",
                        f"영문명: {row.get('name_eng', '')}",
                        f"주최/후원: {sponsor}",
                        f"분야/키워드: {kw}",
                        f"상금: {prize}",
                        f"기간: {period}",
                        f"참가자 수: {row.get('user_count', row.get('participants', 0))}명",
                        f"진행 상태: {'진행중' if row.get('on_going') == 1 else '종료/예정'}",
                    ]))
                    items.append(
                        RawContestItem(
                            source_id=self.source_id,
                            source_name="데이콘 (DACON)",
                            external_id=f"dacon_{cid}",
                            raw_title=name,
                            detail_url=detail_url,
                            organizer_hint=sponsor,
                            period_hint=period,
                            category_hint=self.category_hint,
                            raw_body=body[:3500],
                        )
                    )
                    if len(items) >= max_items:
                        break
            except Exception:
                break

        # 2) DAKER Public Hackathons via official sitemap.xml
        if len(items) < max_items:
            try:
                r_sm = self.session.get(self.DAKER_SITEMAP, timeout=12)
                if r_sm.status_code == 200:
                    urls = [
                        u for u in re.findall(r"<loc>([^<]+)</loc>", r_sm.text)
                        if "/public/hackathons/" in u
                    ]
                    for u in urls[: max(0, max_items - len(items))]:
                        slug = u.rstrip("/").split("/")[-1]
                        ext_id = f"daker_{slug[:40]}"
                        if ext_id in seen:
                            continue
                        seen.add(ext_id)
                        pretty = slug.replace("-", " ").title()
                        body = f"DAKER AI 해커톤: {pretty}\nURL: {u}\n플랫폼: DAKER (DACON AI 서비스/에이전트 해커톤 플랫폼)"
                        items.append(
                            RawContestItem(
                                source_id=self.source_id,
                                source_name="데이콘 / DAKER",
                                external_id=ext_id,
                                raw_title=f"[DAKER] {pretty}",
                                detail_url=u,
                                organizer_hint="DAKER (DACON)",
                                period_hint="",
                                category_hint=self.category_hint,
                                raw_body=body,
                            )
                        )
            except Exception:
                pass

        return items
