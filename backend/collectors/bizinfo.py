from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters, fetch_html_urllib
from backend.config import BIZINFO_API_KEY
from backend.models import RawContestItem


class BizinfoCollector(BaseCollector):
    source_id = "bizinfo"
    source_name = "기업마당 (Bizinfo)"
    category_hint = "중소기업/R&D/지원사업"
    LIST_URL_TPL = "https://www.bizinfo.go.kr/sii/siia/selectSIIA200View.do?cpage={page}"
    BASE_URL = "https://www.bizinfo.go.kr/sii/siia/"

    def collect(self, max_items: int = 45, fetch_details: bool = True) -> List[RawContestItem]:
        if BIZINFO_API_KEY:
            api_items = self._collect_via_api(max_items)
            if api_items:
                return api_items
        return self._collect_via_web(max_items, fetch_details)

    def _collect_via_api(self, max_items: int) -> List[RawContestItem]:
        try:
            resp = self.session.get(
                "https://www.bizinfo.go.kr/uss/rss/bizinfoApi.do",
                params={"crtfcKey": BIZINFO_API_KEY, "dataType": "json", "searchCnt": max_items},
                timeout=15,
            )
            if resp.status_code != 200:
                return []
            rows = resp.json().get("jsonArray", [])
            items: List[RawContestItem] = []
            for row in rows[:max_items]:
                pid = str(row.get("pblancId") or "").strip()
                title = str(row.get("pblancNm") or "").strip()
                if not pid or not title:
                    continue
                detail_url = urljoin("https://www.bizinfo.go.kr", str(row.get("pblancUrl") or ""))
                period = str(row.get("reqstBeginEndDe") or "")
                body = "\n".join(filter(None, [
                    f"공고명: {title}",
                    f"소관기관: {row.get('jrsdInsttNm', '')}",
                    f"수행기관: {row.get('excInsttNm', '')}",
                    f"신청기간: {period}",
                    f"대상: {row.get('trgetNm', '')}",
                    str(row.get("bsnsSumryCn") or ""),
                ]))
                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=pid,
                        raw_title=title,
                        detail_url=detail_url,
                        organizer_hint=str(row.get("jrsdInsttNm") or ""),
                        period_hint=period,
                        category_hint=str(row.get("pldirSportRealmLclasCodeNm") or self.category_hint),
                        raw_body=body[:3500],
                    )
                )
            return items
        except Exception:
            return []

    def _collect_via_web(self, max_items: int, fetch_details: bool) -> List[RawContestItem]:
        items: List[RawContestItem] = []
        seen = set()

        for page in range(1, 18):
            if len(items) >= max_items:
                break
            try:
                html = fetch_html_urllib(self.LIST_URL_TPL.format(page=page), timeout=15)
            except Exception:
                break
            soup = BeautifulSoup(html, "html.parser")
            added = 0
            for a in soup.find_all("a", href=True):
                href = a.get("href", "")
                if "selectSIIA200Detail.do" not in href:
                    continue
                m = re.search(r"pblancId=([A-Za-z0-9_]+)", href)
                pid = m.group(1) if m else href[-30:]
                if pid in seen:
                    continue
                seen.add(pid)

                title = a.get_text(" ", strip=True)
                if len(title) < 4:
                    continue
                tr = a.find_parent("tr")
                cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")] if tr else []
                period = ""
                organizer = ""
                cat = self.category_hint
                for c in cells:
                    if "~" in c and re.search(r"202\d", c):
                        period = c
                    elif c not in title and len(c) <= 20 and not c.isdigit():
                        if not cat or cat == self.category_hint:
                            cat = c
                        elif not organizer:
                            organizer = c

                detail_url = urljoin(self.BASE_URL, href)
                body = f"제목: {title}\n목록정보: {' | '.join(cells)}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        d_html = fetch_html_urllib(detail_url, timeout=12)
                        d_body, posters = extract_main_body_and_posters(
                            d_html, detail_url, [".view_cont", ".board_view", "#content", "main"]
                        )
                        if len(d_body) > 80:
                            body = f"목록정보: {' | '.join(cells)}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=pid,
                        raw_title=title,
                        detail_url=detail_url,
                        organizer_hint=organizer,
                        period_hint=period,
                        category_hint=cat,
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
