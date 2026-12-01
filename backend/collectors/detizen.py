from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from backend.collectors.base import BaseCollector
from backend.config import HTTP_HEADERS
from backend.models import RawContestItem


class DetizenCollector(BaseCollector):
    source_id = "detizen"
    source_name = "대티즌 (Detizen)"
    category_hint = "종합"
    HOME_URL = "https://www.detizen.com/"
    ORIGIN = "https://www.detizen.com"

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        captured_json: List[Any] = []
        html = ""

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(
                    user_agent=HTTP_HEADERS["User-Agent"],
                    locale="ko-KR",
                    viewport={"width": 1366, "height": 900},
                )
                page = context.new_page()

                def _on_response(resp):
                    try:
                        if resp.status == 200 and "application/json" in (resp.headers.get("content-type") or ""):
                            u = resp.url.lower()
                            if any(k in u for k in ["contest", "activity", "list", "post", "item", "feed", "recommend", "pick"]):
                                captured_json.append(resp.json())
                    except Exception:
                        pass

                page.on("response", _on_response)
                page.goto(self.HOME_URL, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(2500)

                # Switch to Classic Mode (일반모드) to load full contest listings
                try:
                    btn = page.locator("button:has-text('일반모드')").first
                    if btn.count() > 0:
                        btn.click()
                        page.wait_for_timeout(3000)
                except Exception:
                    pass

                try:
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.5)")
                    page.wait_for_timeout(1200)
                except Exception:
                    pass
                html = page.content()
            finally:
                browser.close()

        items: List[RawContestItem] = []
        seen = set()

        # 1) Try structured JSON captured from XHR/fetch responses first
        def _walk_json(obj: Any):
            if isinstance(obj, list):
                for el in obj:
                    _walk_json(el)
            elif isinstance(obj, dict):
                title = obj.get("title") or obj.get("name") or obj.get("subject") or obj.get("contestTitle")
                if isinstance(title, str) and len(title.strip()) >= 6 and any(k in obj for k in ("id", "_id", "idx", "contestId", "seq", "deadline", "endDate", "organizer", "host")):
                    cid = str(obj.get("id") or obj.get("_id") or obj.get("idx") or obj.get("contestId") or obj.get("seq") or hashlib.sha256(title.encode()).hexdigest()[:12])
                    if cid not in seen:
                        seen.add(cid)
                        org = str(obj.get("organizer") or obj.get("host") or obj.get("company") or "").strip()
                        end = str(obj.get("deadline") or obj.get("endDate") or obj.get("end_date") or "")[:10]
                        start = str(obj.get("startDate") or obj.get("start_date") or "")[:10]
                        period = f"{start} ~ {end}".strip(" ~")
                        raw_url = str(obj.get("url") or obj.get("link") or obj.get("detailUrl") or "").strip()
                        detail_url = raw_url if raw_url.startswith("http") else (urljoin(self.ORIGIN, raw_url) if raw_url else self.HOME_URL)
                        img = str(obj.get("posterUrl") or obj.get("imageUrl") or obj.get("thumbnail") or "").strip()
                        body = "\n".join(filter(None, [
                            f"제목: {title}",
                            f"주최: {org}" if org else "",
                            f"기간: {period}" if period else "",
                            f"분야: {obj.get('category', '')}" if obj.get("category") else "",
                            f"상금: {obj.get('prize', '')}" if obj.get("prize") else "",
                            str(obj.get("summary") or obj.get("description") or "")[:1200],
                        ]))
                        items.append(
                            RawContestItem(
                                source_id=self.source_id,
                                source_name=self.source_name,
                                external_id=cid,
                                raw_title=title.strip()[:150],
                                detail_url=detail_url,
                                organizer_hint=org[:60],
                                period_hint=period,
                                category_hint=self.category_hint,
                                raw_body=body[:3500],
                                poster_urls=[img] if img.startswith("http") else [],
                            )
                        )
                else:
                    for v in obj.values():
                        if isinstance(v, (list, dict)):
                            _walk_json(v)

        for payload in captured_json:
            _walk_json(payload)
            if len(items) >= max_items:
                return items[:max_items]

        # 2) Fallback: parse rendered Classic Mode DOM cards
        soup = BeautifulSoup(html, "html.parser")
        for el in soup.select("a[href], [class*='card'], [class*='Card'], [class*='item'], [class*='Item'], li"):
            if len(items) >= max_items:
                break
            txt = re.sub(r"\s+", " ", el.get_text(" | ", strip=True)).strip()
            if not (12 <= len(txt) <= 240):
                continue
            if not any(k in txt for k in ["공모전", "경진대회", "공모", "대회", "D-"]):
                continue
            if any(skip in txt for skip in ["로그인", "회원가입", "공모전 추천해줘", "새 대화", "광고서비스"]):
                continue

            parts = [p.strip() for p in txt.split("|") if p.strip()]
            title = next((p for p in parts if len(p) >= 8 and any(k in p for k in ["공모", "대회", "챌린지", "모집", "페스티벌", "디자인", "아이디어"])), parts[0])
            ext_id = hashlib.sha256(title.encode("utf-8")).hexdigest()[:14]
            if ext_id in seen:
                continue
            seen.add(ext_id)

            href = el.get("href", "") if el.name == "a" else ""
            detail_url = urljoin(self.ORIGIN, href) if href and not href.startswith(("#", "javascript")) else self.HOME_URL
            period = next((p for p in parts if "D-" in p or "~" in p), "")
            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=ext_id,
                    raw_title=title[:150],
                    detail_url=detail_url,
                    organizer_hint="대티즌",
                    period_hint=period,
                    category_hint=self.category_hint,
                    raw_body=f"제목: {title}\n기간: {period}\n카드정보: {txt}",
                )
            )
        return items[:max_items]
