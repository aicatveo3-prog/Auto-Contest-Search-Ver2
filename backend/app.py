from __future__ import annotations

import base64
import json
import threading
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from backend.config import BASE_DIR
from backend.database import get_conn, get_today_token_usage, init_db, save_contest_deep_detail
from backend.worker.ai_policy_analyzer import analyze_ai_policy_batch
from backend.worker.deep_analyzer import analyze_contest_deep
from backend.worker.llm_client import OpenCodeDeepSeekClient
from backend.worker.pipeline import load_sources_config, run_collection_pipeline, run_deep_analysis_batch

app = FastAPI(title="공모전 레이더 — OpenCode Go (DeepSeek V4.1) 자동 탐색기", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_run_lock = threading.Lock()
_run_state: Dict[str, Any] = {"running": False, "last_result": None}


@app.on_event("startup")
def on_startup() -> None:
    init_db()


def _calc_dday(deadline_str: Optional[str], is_rolling: bool) -> Optional[int]:
    if is_rolling or not deadline_str:
        return None
    try:
        d = datetime.strptime(deadline_str[:10], "%Y-%m-%d").date()
        return (d - date.today()).days
    except Exception:
        return None


def _row_to_contest(row: Any) -> Dict[str, Any]:
    d = dict(row)
    is_rolling = bool(d.get("is_rolling"))
    deep_raw = d.get("deep_detail_json") or ""
    deep_detail = json.loads(deep_raw) if deep_raw.strip().startswith("{") else None

    prize_breakdown = json.loads(d.get("prize_breakdown_json") or "[]")
    if not prize_breakdown and deep_detail and isinstance(deep_detail.get("prizes"), list):
        prize_breakdown = deep_detail.get("prizes")[:6]

    eligibility_detail = (d.get("eligibility_detail") or "").strip()
    if not eligibility_detail and deep_detail:
        if deep_detail.get("eligibility_short"):
            eligibility_detail = str(deep_detail["eligibility_short"]).strip()
        elif isinstance(deep_detail.get("eligibility"), list) and deep_detail["eligibility"]:
            eligibility_detail = " · ".join(str(x).strip() for x in deep_detail["eligibility"][:2] if str(x).strip())[:160]

    deliverable_detail = (d.get("deliverable_detail") or "").strip()
    if not deliverable_detail and deep_detail:
        if deep_detail.get("deliverable"):
            deliverable_detail = str(deep_detail["deliverable"]).strip()
        elif deep_detail.get("how_to_apply"):
            deliverable_detail = str(deep_detail["how_to_apply"]).strip()[:140]

    summary_3lines = json.loads(d.get("summary_3lines_json") or "[]")
    card_description = (d.get("card_description") or "").strip()
    if not card_description:
        if deep_detail and deep_detail.get("overview"):
            card_description = str(deep_detail["overview"]).strip()[:240]
        elif summary_3lines:
            card_description = " ".join(str(x).strip() for x in summary_3lines[:2] if str(x).strip())[:240]

    return {
        "id": d["id"],
        "title": d["title"],
        "organizer": d["organizer"],
        "categories": json.loads(d.get("categories_json") or "[]"),
        "target_audience": json.loads(d.get("target_audience_json") or "[]"),
        "start_date": d.get("start_date"),
        "deadline_date": d.get("deadline_date"),
        "dday": _calc_dday(d.get("deadline_date"), is_rolling),
        "is_rolling": is_rolling,
        "prize_total_krw": d.get("prize_total_krw"),
        "prize_summary": d.get("prize_summary") or "",
        "prize_breakdown": prize_breakdown,
        "eligibility_detail": eligibility_detail,
        "deliverable_detail": deliverable_detail,
        "card_description": card_description,
        "summary_3lines": summary_3lines,
        "tags": json.loads(d.get("tags_json") or "[]"),
        "apply_url": d["apply_url"],
        "poster_url": d.get("poster_url") or "",
        "confidence_score": d.get("confidence_score", 0.8),
        "sources": json.loads(d.get("sources_json") or "[]"),
        "primary_source_id": d["primary_source_id"],
        "primary_source_name": d["primary_source_name"],
        "attachments": json.loads(d.get("attachments_json") or "[]"),
        "deep_detail": deep_detail,
        "deep_analyzed_at": d.get("deep_analyzed_at") or "",
        "ai_policy": d.get("ai_policy") or "unspecified",
        "ai_policy_note": d.get("ai_policy_note") or "",
        "updated_at": d["updated_at"],
    }


@app.get("/")
def serve_index():
    return FileResponse(BASE_DIR / "frontend" / "index.html")


@app.get("/api/contests")
def list_contests(
    q: str = Query(default="", description="검색어"),
    source: str = Query(default="", description="출처 source_id"),
    category: str = Query(default="", description="카테고리"),
    ai_policy: str = Query(default="", description="required | allowed | usable | prohibited | unspecified"),
    only_open: bool = Query(default=False, description="마감되지 않은 공고만"),
    only_deep: bool = Query(default=False, description="심층 요약 완료된 공고만"),
    min_days: int = Query(default=0, ge=0, le=365, description="최소 남은 일수 (D-N 이상, 0=제한없음)"),
    sort: str = Query(default="deadline", description="deadline | deadline_desc | latest | prize"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=60, ge=1, le=1000),
):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM contests WHERE is_active=1 ORDER BY updated_at DESC").fetchall()

    items = [_row_to_contest(r) for r in rows]

    if q.strip():
        ql = q.strip().lower()
        items = [
            it for it in items
            if ql in it["title"].lower()
            or ql in it["organizer"].lower()
            or ql in it["ai_policy_note"].lower()
            or ql in it["eligibility_detail"].lower()
            or ql in it["deliverable_detail"].lower()
            or ql in it["prize_summary"].lower()
            or any(ql in t.lower() for t in it["tags"])
            or any(ql in s.lower() for s in it["summary_3lines"])
        ]
    if source.strip():
        items = [it for it in items if it["primary_source_id"] == source.strip()]
    if category.strip():
        items = [it for it in items if category.strip() in it["categories"]]
    if ai_policy.strip():
        ap = ai_policy.strip().lower()
        if ap == "usable":
            items = [it for it in items if it["ai_policy"] in ("required", "allowed")]
        else:
            items = [it for it in items if it["ai_policy"] == ap]
    if only_open:
        items = [it for it in items if it["is_rolling"] or it["dday"] is None or it["dday"] >= 0]
    if min_days > 0:
        items = [
            it for it in items
            if it["is_rolling"] or (it["dday"] is not None and it["dday"] >= min_days)
        ]
    if only_deep:
        items = [it for it in items if it["deep_detail"] is not None]

    if sort == "deadline":
        def _dl_key(it):
            if it["dday"] is None:
                return (1, 9999)
            if it["dday"] < 0:
                return (2, -it["dday"])
            return (0, it["dday"])
        items.sort(key=_dl_key)
    elif sort == "deadline_desc":
        def _dl_desc_key(it):
            if it["dday"] is None:
                return (1, 0)
            if it["dday"] < 0:
                return (2, -it["dday"])
            return (0, -it["dday"])
        items.sort(key=_dl_desc_key)
    elif sort == "prize":
        items.sort(key=lambda it: it["prize_total_krw"] or -1, reverse=True)
    else:
        items.sort(key=lambda it: it["updated_at"], reverse=True)

    total = len(items)
    sliced = items[offset : offset + limit]
    return {"total": total, "offset": offset, "limit": limit, "has_more": (offset + len(sliced)) < total, "items": sliced}


@app.get("/api/stats")
def get_stats():
    with get_conn() as conn:
        total_contests = conn.execute("SELECT COUNT(*) FROM contests WHERE is_active=1").fetchone()[0]
        deep_analyzed_count = conn.execute(
            "SELECT COUNT(*) FROM contests WHERE is_active=1 AND deep_detail_json IS NOT NULL AND deep_detail_json != ''"
        ).fetchone()[0]
        raw_stats = dict(conn.execute("SELECT status, COUNT(*) FROM raw_items GROUP BY status").fetchall())
        ai_policy_counts = dict(
            conn.execute("SELECT COALESCE(ai_policy, 'unspecified'), COUNT(*) FROM contests WHERE is_active=1 GROUP BY ai_policy").fetchall()
        )
        by_source = [
            dict(r)
            for r in conn.execute(
                "SELECT primary_source_id AS source_id, primary_source_name AS source_name, COUNT(*) AS count "
                "FROM contests GROUP BY primary_source_id ORDER BY count DESC"
            ).fetchall()
        ]
        recent_runs = [
            dict(r)
            for r in conn.execute("SELECT * FROM crawl_runs ORDER BY id DESC LIMIT 20").fetchall()
        ]
        llm_logs = [
            dict(r)
            for r in conn.execute("SELECT * FROM llm_usage_logs ORDER BY id DESC LIMIT 20").fetchall()
        ]
        rejected_items = [
            dict(r)
            for r in conn.execute(
                "SELECT source_id, raw_title, error_msg AS reason, detail_url, last_seen_at "
                "FROM raw_items WHERE status='rejected' ORDER BY id DESC LIMIT 25"
            ).fetchall()
        ]
        heals = [
            dict(r)
            for r in conn.execute("SELECT * FROM heal_events ORDER BY id DESC LIMIT 10").fetchall()
        ]
        last_crawl_row = conn.execute(
            "SELECT MAX(finished_at) AS last_at FROM crawl_runs WHERE status='ok' AND finished_at IS NOT NULL"
        ).fetchone()
        last_collected_at = (last_crawl_row["last_at"] or "") if last_crawl_row else ""

    # Also check state.json from daily_runner.py in case daily run recorded a newer timestamp
    state_path = BASE_DIR / "state.json"
    today_new_count = 0
    if state_path.exists():
        try:
            st_json = json.loads(state_path.read_text(encoding="utf-8"))
            st_run_at = (st_json.get("last_run_at") or "").strip()
            if st_run_at and st_run_at > last_collected_at:
                last_collected_at = st_run_at
            if st_json.get("last_success_date") == date.today().isoformat():
                today_new_count = int(st_json.get("last_new_count") or 0)
        except Exception:
            pass

    last_collected_date = last_collected_at[:10] if len(last_collected_at) >= 10 else ""

    return {
        "total_contests": total_contests,
        "deep_analyzed_count": deep_analyzed_count,
        "last_collected_at": last_collected_at,
        "last_collected_date": last_collected_date,
        "today_new_count": today_new_count,
        "raw_stats": raw_stats,
        "ai_policy_counts": ai_policy_counts,
        "today_tokens": get_today_token_usage(),
        "by_source": by_source,
        "sources_config": load_sources_config(),
        "recent_runs": recent_runs,
        "llm_logs": llm_logs,
        "rejected_items": rejected_items,
        "heal_events": heals,
        "pipeline_state": _run_state,
    }


class CollectTriggerReq(BaseModel):
    sources: Optional[List[str]] = None
    max_items: int = 8
    process_with_llm: bool = True
    deep_analyze: bool = True


class UploadDocReq(BaseModel):
    filename: str
    content_base64: str


@app.post("/api/contests/{contest_id}/deep-analyze")
def deep_analyze_one(contest_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM contests WHERE id=?", (contest_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="공모전을 찾을 수 없습니다.")

    client = OpenCodeDeepSeekClient()
    try:
        deep, atts, meta = analyze_contest_deep(
            client=client,
            title=row["title"],
            organizer=row["organizer"],
            detail_url=row["apply_url"],
        )
        save_contest_deep_detail(contest_id, deep, atts)
        with get_conn() as conn:
            updated = conn.execute("SELECT * FROM contests WHERE id=?", (contest_id,)).fetchone()
        return {"ok": True, "contest": _row_to_contest(updated), "meta": meta}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"심층 분석 실패: {exc}")


@app.post("/api/contests/{contest_id}/upload-doc")
def upload_and_analyze_doc(contest_id: int, req: UploadDocReq):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM contests WHERE id=?", (contest_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="공모전을 찾을 수 없습니다.")

    try:
        raw_bytes = base64.b64decode(req.content_base64)
    except Exception:
        raise HTTPException(status_code=400, detail="파일 디코딩에 실패했습니다.")
    if len(raw_bytes) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="파일 크기는 15MB 이하만 지원합니다.")

    client = OpenCodeDeepSeekClient()
    try:
        deep, atts, meta = analyze_contest_deep(
            client=client,
            title=row["title"],
            organizer=row["organizer"],
            detail_url=row["apply_url"],
            uploaded_file=(req.filename, raw_bytes),
        )
        save_contest_deep_detail(contest_id, deep, atts)
        with get_conn() as conn:
            updated = conn.execute("SELECT * FROM contests WHERE id=?", (contest_id,)).fetchone()
        return {"ok": True, "contest": _row_to_contest(updated), "meta": meta}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"문서 분석 실패: {exc}")


@app.post("/api/analyze-ai-policy")
def trigger_ai_policy_analysis(recheck: bool = Query(default=False)):
    if not _run_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"message": "이미 수집/분석 파이프라인이 실행 중입니다."})

    def _worker():
        try:
            _run_state["running"] = True
            res = analyze_ai_policy_batch(only_unanalyzed=not recheck, fetch_missing_pages=True, batch_size=8)
            _run_state["last_result"] = res
        finally:
            _run_state["running"] = False
            _run_lock.release()

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "message": "DeepSeek V4.1이 전체 공고의 AI 활용 규정(필수/허용/금지)을 분석 중입니다."}


@app.post("/api/deep-analyze-all")
def trigger_deep_analyze_all(limit: int = Query(default=25, ge=1, le=100)):
    if not _run_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"message": "이미 수집/분석 파이프라인이 실행 중입니다."})

    def _worker():
        try:
            _run_state["running"] = True
            res = run_deep_analysis_batch(limit=limit)
            _run_state["last_result"] = res
        finally:
            _run_state["running"] = False
            _run_lock.release()

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "message": f"미분석 공고 최대 {limit}건의 첨부문서·포스터 심층 분석을 시작했습니다."}


@app.post("/api/collect")
def trigger_collect(req: CollectTriggerReq):
    if not _run_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"message": "이미 수집 파이프라인이 실행 중입니다."})

    def _worker():
        try:
            _run_state["running"] = True
            res = run_collection_pipeline(
                source_ids=req.sources,
                max_items_per_source=req.max_items,
                process_with_llm=req.process_with_llm,
            )
            if req.deep_analyze:
                res["deep_analysis"] = run_deep_analysis_batch(limit=25)
            _run_state["last_result"] = res
        finally:
            _run_state["running"] = False
            _run_lock.release()

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "message": "DeepSeek V4.1 수집 및 첨부문서 심층 분석 파이프라인을 시작했습니다."}
