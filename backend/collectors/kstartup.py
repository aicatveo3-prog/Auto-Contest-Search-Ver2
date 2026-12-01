from __future__ import annotations

import re
from typing import List

from bs4 import BeautifulSoup

from backend.collectors.base import BaseCollector, extract_main_body_and_posters
from backend.config import DATA_GO_KR_API_KEY
from backend.models import RawContestItem


class KStartupCollector(BaseCollector):
    source_id = "kstartup"
    source_name = "K-Startup (창업지원포털)"
    category_hint = "창업/사업화"
    LIST_URL_TPL = "https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do?page={page}"
    DETAIL_TPL = "https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do?schM=view&pbancSn={pbanc_sn}"

    def collect(self, max_items: int = 45, fetch_details: bool = True) -> List[RawContestItem]:
        if DATA_GO_KR_API_KEY:
            api_items = self._collect_via_api(max_items)
            if api_items:
                return api_items
        return self._collect_via_web(max_items, fetch_details)

    def _collect_via_api(self, max_items: int) -> List[RawContestItem]:
        try:
            url = "https://apis.data.go.kr/B552735/kisedKstartupService01/getAnnouncementInformation01"
            resp = self.session.get(
                url,
                params={"serviceKey": DATA_GO_KR_API_KEY, "page": 1, "perPage": max_items, "returnType": "json"},
                timeout=15,
            )
            if resp.status_code != 200:
                return []
            data = resp.json().get("data", [])
            items: List[RawContestItem] = []
            for row in data[:max_items]:
                sn = str(row.get("pbanc_sn") or row.get("id") or "")
                title = str(row.get("biz_pbanc_nm") or "").strip()
                if not sn or not title:
                    continue
                detail_url = row.get("detl_pg_url") or self.DETAIL_TPL.format(pbanc_sn=sn)
                period = f"{row.get('pbanc_rcpt_bgng_dt', '')} ~ {row.get('pbanc_rcpt_end_dt', '')}".strip(" ~")
                body = "\n".join(filter(None, [
                    f"사업명: {title}",
                    f"주관기관: {row.get('pbanc_ntrp_nm', '')}",
                    f"지원분야: {row.get('supt_biz_clsfc', '')}",
                    f"대상: {row.get('aply_trgt', '')}",
                    f"접수기간: {period}",
                    str(row.get("pbanc_ctnt") or ""),
                ]))
                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=sn,
                        raw_title=title,
                        detail_url=detail_url,
                        organizer_hint=str(row.get("pbanc_ntrp_nm") or ""),
                        period_hint=period,
                        category_hint=str(row.get("supt_biz_clsfc") or self.category_hint),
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
                resp = self.session.get(self.LIST_URL_TPL.format(page=page), timeout=15)
                if resp.status_code != 200:
                    break
            except Exception:
                break
            soup = BeautifulSoup(resp.text, "html.parser")
            added = 0
            for li in soup.select("#bizPbancList li, .board_list-wrap li"):
                a = li.find("a", href=True)
                tit = li.select_one(".tit, p.tit, .subject")
                if not a or not tit:
                    continue
                href = a.get("href", "")
                m = re.search(r"go_view\((\d+)\)", href)
                if not m:
                    continue
                pbanc_sn = m.group(1)
                if pbanc_sn in seen:
                    continue
                seen.add(pbanc_sn)

                title = re.sub(r"\s*새로운게시글\s*$", "", tit.get_text(" ", strip=True)).strip()
                spans = [sp.get_text(" ", strip=True) for sp in li.select(".top span, .bottom span, .list_info span, .flag, .day") if sp.get_text(strip=True)]
                meta_text = " | ".join(dict.fromkeys(spans))
                detail_url = self.DETAIL_TPL.format(pbanc_sn=pbanc_sn)

                organizer = ""
                period = ""
                for sp in spans:
                    if "마감" in sp or "D-" in sp or "등록일자" in sp or "~" in sp:
                        period = f"{period} {sp}".strip()
                    elif len(sp) >= 3 and sp not in title and not any(k in sp for k in ["공공", "지자체", "교육", "민간", "조회"]):
                        if not organizer:
                            organizer = sp

                body = f"제목: {title}\n메타정보: {meta_text}"
                posters: List[str] = []
                if fetch_details:
                    try:
                        self._sleep()
                        dr = self.session.get(detail_url, timeout=12)
                        if dr.status_code == 200:
                            d_body, posters = extract_main_body_and_posters(
                                dr.text, detail_url, [".board_view-wrap", ".information_box-wrap", ".view_cont", "#content"]
                            )
                            if len(d_body) > 80:
                                body = f"메타정보: {meta_text}\n\n{d_body}"
                    except Exception:
                        pass

                items.append(
                    RawContestItem(
                        source_id=self.source_id,
                        source_name=self.source_name,
                        external_id=pbanc_sn,
                        raw_title=title,
                        detail_url=detail_url,
                        organizer_hint=organizer,
                        period_hint=period,
                        category_hint=self.category_hint,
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
