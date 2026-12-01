from __future__ import annotations

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup

from backend.database import get_conn, init_db, update_contest_card_specs
from backend.worker.llm_client import OpenCodeDeepSeekClient

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

CARD_SPEC_SYSTEM_PROMPT = """당신은 대한민국 공모전·해커톤·지원사업 요약 전문 AI입니다.
첫페이지 목록 카드에서 사용자가 클릭 전에 바로 핵심을 파악할 수 있도록, 입력된 각 공모전의 본문/요강에서 다음 3가지를 정확하고 구체적으로 추출해 JSON 배열로 반환하세요.

[추출 항목 4가지]
1. `card_description`: 이 공모전이 어떤 목적·주제의 대회인지 한눈에 이해되는 친절한 한국어 설명 1~2문장(화면에서 2~3줄 분량, 약 65~135자). 아래 제작/상금/자격 항목과 중복 나열하지 말고 "무엇을 위한 어떤 공모전인지·핵심 주제/취지" 중심으로 자연스럽게 작성하세요.
2. `prize_breakdown`: 등급별 상금·지원금 배열 (최대 5개).
   - 1등/대상, 2등/최우수, 3등/우수, 장려상 등 등수별 상금이 원문에 있으면 반드시 각 등급을 분리해서 적으세요.
     예: [{"rank": "대상(1등)", "amount": "500만원", "note": "1팀"}, {"rank": "최우수(2등)", "amount": "200만원", "note": "2팀"}, {"rank": "우수(3등)", "amount": "100만원", "note": "3팀"}]
   - 영문 달러 상금($)은 달러와 원화 환산(1달러≈1,400원)을 깔끔히 표기하세요. 예: {"rank": "1등", "amount": "$5,000 (약 700만원)", "note": "1팀"}
   - 지원사업·보조금처럼 등수가 없고 지원 한도가 있는 경우: [{"rank": "지원금", "amount": "최대 2,215만원", "note": "기업당"}]
   - 현금 상금 대신 공간·물품·인증서 등 비현금 혜택인 경우: [{"rank": "혜택", "amount": "전시공간·홍보물 지원", "note": "1개월"}]
   - 원문에 상금/혜택 금액 정보가 전혀 없을 때만 빈 배열 [] 로 두세요. 추측하거나 지어내지 마세요.
3. `eligibility_detail`: 참가 자격을 구체적으로 1줄(최대 75자) 요약.
   - 연령, 신분(초/중/고/대학생/청년/예비창업자/중소기업 등), 지역 제한, 개인/팀 인원 제한을 원문에 있는 대로 살리세요.
   - 예: "만 9~24세 청소년(학교밖 포함), 개인 또는 4인 이하 팀" / "전국 누구나(연령·국적 무관), 개인·팀 가능" / "인천 소재 바이오 중소·벤처기업"
4. `deliverable_detail`: 참가자가 구체적으로 무엇을 만들어 제출해야 하는지 1줄(최대 80자) 명확 요약.
   - 형식(영상/포스터/로고/웹·앱 시제품/기획서/아이디어 제안서/에세이 등), 분량·규격, 주제를 핵심만 담으세요.
   - 예: "30초~2분 세로 숏폼 영상(MP4, AI 70% 이내 허용)" / "학교폭력 예방 UCC 영상(3분 이내) + 참가신청서" / "브랜드 로고 디자인 시안(JPG/AI)"

[출력 형식 — 반드시 아래 JSON 배열만 출력, 설명·마크다운 금지]
[
  {
    "contest_id": 123,
    "card_description": "공모전의 취지와 핵심 주제를 알기 쉽게 풀어쓴 1~2문장 설명",
    "prize_breakdown": [{"rank": "대상", "amount": "100만원", "note": "1팀"}],
    "prize_summary": "총상금 300만원 (대상 100만원 외)",
    "eligibility_detail": "구체적인 참가 자격 1줄",
    "deliverable_detail": "무엇을 만들어 제출해야 하는지 1줄"
  }
]
"""

CARD_DESC_ONLY_PROMPT = """당신은 공모전·해커톤·지원사업 소개 문구 작성 전문 AI입니다.
첫페이지 카드의 '제작 / 상금 / 자격' 박스 바로 위에 들어갈 **간단하고 명확한 공모전 설명(1~2문장, 화면 2~3줄 분량, 약 65~135자)**을 각 공고마다 작성해 JSON 배열로 반환하세요.

[작성 규칙]
- 이 공모전이 **어떤 취지·주제의 대회인지**, 참가자가 **어떤 맥락/주제로 도전하는지** 처음 보는 사람도 3초 만에 이해하도록 자연스러운 한국어로 쓰세요.
- 영문 공고(Devpost 등)도 자연스러운 한국어로 작성하세요.
- 아래에 이미 별도로 표시되는 상금 표·자격 문구를 기계적으로 복붙하지 말고, 공모전의 매력과 핵심 주제를 부드럽게 요약하세요.
- 입력된 모든 `contest_id`를 빠짐없이 반환하세요.
- 반드시 아래 JSON 배열만 출력하세요 (설명·마크다운 금지).

[
  {
    "contest_id": 123,
    "card_description": "서울의 숨은 정책과 시민 체감 혜택을 숏폼 영상으로 널리 알리기 위해 서울특별시가 주최하는 시민 참여형 영상 공모전입니다. 일상 속 서울 정책 체험기나 추천 꿀팁을 자유로운 형식으로 담아 출품할 수 있습니다."
  }
]
"""


def _fetch_live_snippet(url: str) -> str:
    if not url or not url.startswith("http"):
        return ""
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200 or len(r.text) < 250:
            return ""
        sp = BeautifulSoup(r.text, "html.parser")
        for tag in sp(["script", "style", "noscript", "header", "footer", "nav", "svg"]):
            tag.decompose()
        txt = re.sub(r"\n{3,}", "\n\n", sp.get_text("\n", strip=True))
        return txt[:2600]
    except Exception:
        return ""


def _build_item_payload(row: Dict[str, Any], live_text: str = "") -> Dict[str, Any]:
    dd_raw = row.get("deep_detail_json") or ""
    dd = json.loads(dd_raw) if dd_raw.strip().startswith("{") else None
    item: Dict[str, Any] = {
        "contest_id": row["id"],
        "source": row["primary_source_name"],
        "title": row["title"],
        "organizer": row["organizer"],
        "prize_hint": row.get("prize_summary") or "",
        "target_hint": json.loads(row.get("target_audience_json") or "[]"),
        "summary_hint": json.loads(row.get("summary_3lines_json") or "[]"),
    }
    if dd:
        item["deep_overview"] = (dd.get("overview") or "")[:300]
        item["deep_prizes"] = (dd.get("prizes") or [])[:5]
        item["deep_eligibility"] = (dd.get("eligibility") or [])[:3]
        item["deep_how_to_apply"] = (dd.get("how_to_apply") or "")[:180]
    elif live_text:
        item["webpage_text"] = live_text[:950]
    elif row.get("raw_body"):
        item["raw_body"] = (row["raw_body"] or "")[:900]
    return item


def select_target_contests(limit: int = 200, only_missing: bool = True) -> List[Dict[str, Any]]:
    today = date.today().isoformat()
    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT c.id, c.title, c.organizer, c.apply_url, c.deadline_date, c.is_rolling,
                       c.prize_summary, c.target_audience_json, c.summary_3lines_json,
                       c.primary_source_name, c.deep_detail_json,
                       c.prize_breakdown_json, c.eligibility_detail, c.deliverable_detail,
                       (SELECT r.raw_body FROM raw_items r WHERE r.detail_url = c.apply_url ORDER BY r.id DESC LIMIT 1) AS raw_body
                FROM contests c
                WHERE c.is_active = 1
                """
            ).fetchall()
        ]

    # Sort to prioritize:
    # 1) All open deep-summarized contests (shown first when 심층요약만 is ON) by deadline ASC
    # 2) Top open non-deep contests (shown on first page in default view) by deadline ASC
    def _sort_key(r: Dict[str, Any]):
        dl = r.get("deadline_date") or ""
        is_open = bool(r.get("is_rolling")) or not dl or dl >= today
        has_deep = bool((r.get("deep_detail_json") or "").strip().startswith("{"))
        if is_open and dl and dl >= today:
            dl_bucket = (0, dl)
        elif is_open:
            dl_bucket = (1, "9999-99-99")
        else:
            dl_bucket = (2, dl or "0000-00-00")
        return (0 if is_open else 1, 0 if has_deep else 1, dl_bucket, -r["id"])

    if only_missing:
        rows = [
            r for r in rows
            if not (r.get("deliverable_detail") or "").strip()
            or not (r.get("eligibility_detail") or "").strip()
        ]

    # Interleave: take all open deep first (up to 130), then fill remaining with soonest-deadline open contests
    rows.sort(key=_sort_key)
    open_deep = [r for r in rows if (r.get("deep_detail_json") or "").strip().startswith("{")]
    others = [r for r in rows if not (r.get("deep_detail_json") or "").strip().startswith("{")]
    # Re-sort others purely by deadline so default Explore page #1 (first 60 cards) is 100% covered!
    def _explore_key(r: Dict[str, Any]):
        dl = r.get("deadline_date") or ""
        if dl and dl >= today:
            return (0, dl, -r["id"])
        if r.get("is_rolling") or not dl:
            return (1, "9999-99-99", -r["id"])
        return (2, dl, -r["id"])
    others.sort(key=_explore_key)

    selected = open_deep[:limit]
    if len(selected) < limit:
        selected.extend(others[: limit - len(selected)])
    return selected


def run_card_spec_enrichment(
    limit: int = 200,
    batch_size: int = 10,
    workers: int = 4,
    only_missing: bool = True,
) -> Dict[str, Any]:
    init_db()
    targets = select_target_contests(limit=limit, only_missing=only_missing)
    if not targets:
        return {"selected": 0, "updated": 0, "failed_batches": 0}

    # Fetch live webpage snippets in parallel ONLY for items without deep_detail_json
    need_fetch = [r for r in targets if not (r.get("deep_detail_json") or "").strip().startswith("{")]
    live_map: Dict[int, str] = {}
    if need_fetch:
        print(f"[CardSpec] Fetching live detail pages for {len(need_fetch)} non-deep contests...", flush=True)
        with ThreadPoolExecutor(max_workers=15) as pool:
            futs = {pool.submit(_fetch_live_snippet, r["apply_url"]): r["id"] for r in need_fetch}
            for fut in as_completed(futs):
                cid = futs[fut]
                try:
                    live_map[cid] = fut.result()
                except Exception:
                    live_map[cid] = ""

    payloads = [_build_item_payload(r, live_map.get(r["id"], "")) for r in targets]
    batches = [payloads[i : i + batch_size] for i in range(0, len(payloads), batch_size)]
    print(f"[CardSpec] Running DeepSeek V4.1 on {len(payloads)} contests ({len(batches)} batches, {workers} workers)...", flush=True)

    updated = 0
    failed_batches = 0
    errors: List[str] = []

    def _process_batch(b_idx: int, batch: List[Dict[str, Any]]):
        client = OpenCodeDeepSeekClient()
        last_err = None
        for attempt in range(2):
            try:
                parsed, meta = client.complete_json(
                    system_prompt=CARD_SPEC_SYSTEM_PROMPT,
                    user_prompt=json.dumps(batch, ensure_ascii=False),
                    task_type="card_specs",
                    items_count=len(batch),
                    timeout_sec=120,
                )
                if isinstance(parsed, dict):
                    parsed = parsed.get("results") or parsed.get("items") or [parsed]
                if not isinstance(parsed, list):
                    raise ValueError(f"Expected JSON array, got {type(parsed)}")
                return b_idx, parsed, meta
            except Exception as e:
                last_err = e
        raise last_err

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_process_batch, idx, b): (idx, b) for idx, b in enumerate(batches)}
        for fut in as_completed(futs):
            b_idx, b = futs[fut]
            valid_ids = {x["contest_id"] for x in b}
            try:
                _, results, meta = fut.result()
                b_saved = 0
                for obj in results:
                    if not isinstance(obj, dict):
                        continue
                    cid = obj.get("contest_id")
                    if cid not in valid_ids:
                        continue
                    pb = obj.get("prize_breakdown") if isinstance(obj.get("prize_breakdown"), list) else []
                    clean_pb = []
                    for p in pb[:6]:
                        if isinstance(p, dict) and (p.get("rank") or p.get("amount")):
                            clean_pb.append({
                                "rank": str(p.get("rank") or "").strip()[:30],
                                "amount": str(p.get("amount") or "").strip()[:45],
                                "note": str(p.get("note") or "").strip()[:30],
                            })
                    elig = str(obj.get("eligibility_detail") or "").strip()
                    deliv = str(obj.get("deliverable_detail") or "").strip()
                    psum = str(obj.get("prize_summary") or "").strip()
                    cdesc = str(obj.get("card_description") or "").strip()
                    update_contest_card_specs(
                        contest_id=int(cid),
                        prize_breakdown=clean_pb,
                        eligibility_detail=elig,
                        deliverable_detail=deliv,
                        prize_summary=psum,
                        card_description=cdesc,
                    )
                    b_saved += 1
                updated += b_saved
                print(
                    f"[CardSpec] Batch {b_idx + 1}/{len(batches)} OK: +{b_saved}/{len(b)} "
                    f"({meta.get('latency_ms', 0)/1000:.1f}s, total={updated})",
                    flush=True,
                )
            except Exception as exc:
                failed_batches += 1
                err_s = str(exc)[:220]
                errors.append(f"Batch {b_idx + 1}: {err_s}")
                print(f"[CardSpec] Batch {b_idx + 1}/{len(batches)} FAILED: {err_s}", flush=True)

    return {
        "selected": len(targets),
        "updated": updated,
        "failed_batches": failed_batches,
        "errors": errors[:5],
    }


def run_card_description_only(
    limit: int = 210,
    batch_size: int = 10,
    workers: int = 5,
) -> Dict[str, Any]:
    init_db()
    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, primary_source_name, title, organizer,
                       deliverable_detail, eligibility_detail, summary_3lines_json, deep_detail_json
                FROM contests
                WHERE is_active = 1
                  AND deliverable_detail != ''
                  AND (card_description IS NULL OR card_description = '')
                ORDER BY
                  CASE WHEN deep_detail_json != '' THEN 0 ELSE 1 END,
                  id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        ]
    if not rows:
        return {"selected": 0, "updated": 0, "failed_batches": 0}

    payloads = []
    for r in rows:
        dd_raw = r.get("deep_detail_json") or ""
        dd = json.loads(dd_raw) if dd_raw.strip().startswith("{") else None
        payloads.append({
            "contest_id": r["id"],
            "source": r["primary_source_name"],
            "title": r["title"],
            "organizer": r["organizer"],
            "deliverable": r["deliverable_detail"],
            "summary": json.loads(r["summary_3lines_json"] or "[]")[:2],
            "overview": (dd.get("overview") or "")[:240] if dd else "",
        })

    batches = [payloads[i : i + batch_size] for i in range(0, len(payloads), batch_size)]
    print(f"[CardDesc] Running DeepSeek V4.1 on {len(payloads)} contests ({len(batches)} batches, {workers} workers)...", flush=True)

    updated = 0
    failed_batches = 0

    def _run_batch(b_idx: int, batch: List[Dict[str, Any]]):
        client = OpenCodeDeepSeekClient()
        last_err = None
        for _ in range(2):
            try:
                parsed, meta = client.complete_json(
                    system_prompt=CARD_DESC_ONLY_PROMPT,
                    user_prompt=json.dumps(batch, ensure_ascii=False),
                    task_type="card_desc",
                    items_count=len(batch),
                    timeout_sec=120,
                )
                if isinstance(parsed, dict):
                    parsed = parsed.get("results") or parsed.get("items") or [parsed]
                if not isinstance(parsed, list):
                    raise ValueError(f"Expected JSON array, got {type(parsed)}")
                return b_idx, parsed, meta
            except Exception as e:
                last_err = e
        raise last_err

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_batch, idx, b): (idx, b) for idx, b in enumerate(batches)}
        for fut in as_completed(futs):
            b_idx, b = futs[fut]
            valid_ids = {x["contest_id"] for x in b}
            try:
                _, results, meta = fut.result()
                b_saved = 0
                for obj in results:
                    if not isinstance(obj, dict):
                        continue
                    cid = obj.get("contest_id")
                    desc = str(obj.get("card_description") or "").strip()
                    if cid in valid_ids and desc:
                        update_contest_card_specs(contest_id=int(cid), card_description=desc)
                        b_saved += 1
                updated += b_saved
                print(
                    f"[CardDesc] Batch {b_idx + 1}/{len(batches)} OK: +{b_saved}/{len(b)} "
                    f"({meta.get('latency_ms', 0)/1000:.1f}s, total={updated})",
                    flush=True,
                )
            except Exception as exc:
                failed_batches += 1
                print(f"[CardDesc] Batch {b_idx + 1}/{len(batches)} FAILED: {str(exc)[:180]}", flush=True)

    return {"selected": len(rows), "updated": updated, "failed_batches": failed_batches}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--desc-only", action="store_true")
    args = parser.parse_args()
    if args.desc_only:
        res = run_card_description_only(
            limit=args.limit,
            batch_size=args.batch_size,
            workers=args.workers,
        )
    else:
        res = run_card_spec_enrichment(
            limit=args.limit,
            batch_size=args.batch_size,
            workers=args.workers,
            only_missing=not args.force,
        )
    print("FINAL_RESULT:", json.dumps(res, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
