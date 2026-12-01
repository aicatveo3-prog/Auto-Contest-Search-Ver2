from __future__ import annotations

import json
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import yaml

from backend.collectors.registry import get_collector
from backend.config import BASE_DIR, BATCH_SIZE_PER_CALL, MAX_LLM_CALLS_PER_RUN
from backend.database import (
    get_conn,
    get_pending_raw_items,
    init_db,
    log_crawl_run,
    mark_raw_status,
    save_contest_deep_detail,
    upsert_contest,
    upsert_raw_item,
    utcnow_iso,
)
from backend.healer.auto_heal import record_and_diagnose_failure
from backend.worker.deduplicator import find_or_make_canonical_key
from backend.worker.deep_analyzer import analyze_contest_deep
from backend.worker.extractor import extract_batch_with_deepseek
from backend.worker.llm_client import BudgetExceededError, OpenCodeDeepSeekClient

PLAYWRIGHT_SOURCES = {"loud", "spectory", "detizen", "seoul_project"}
_DB_WRITE_LOCK = threading.Lock()


def load_sources_config() -> List[Dict[str, Any]]:
    cfg_path = BASE_DIR / "sources.yaml"
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return [s for s in data.get("sources", []) if s.get("enabled", True)]


def run_collection_pipeline(
    source_ids: Optional[List[str]] = None,
    max_items_per_source: Optional[int] = None,
    fetch_details: bool = True,
    process_with_llm: bool = True,
    batch_size: int = 10,
    skip_fetch: bool = False,
    retry_errors: bool = False,
    llm_workers: int = 3,
    since_days: Optional[int] = 95,
    model_override: Optional[str] = None,
) -> Dict[str, Any]:
    init_db()
    sources = load_sources_config()
    if source_ids:
        sources = [s for s in sources if s["id"] in source_ids]

    if retry_errors:
        with get_conn() as conn:
            conn.execute("UPDATE raw_items SET status='pending', error_msg='' WHERE status='error'")

    source_name_map = {s["id"]: s["name"] for s in load_sources_config()}
    summary: Dict[str, Any] = {
        "started_at": utcnow_iso(),
        "sources": {},
        "llm_batches": 0,
        "total_fetched": 0,
        "total_new_or_changed": 0,
        "total_accepted": 0,
        "total_rejected": 0,
        "errors": [],
    }

    # Stage 1: Deterministic collection & hash diffing (0 LLM tokens)
    if not skip_fetch:
        def _collect_one(src: Dict[str, Any]):
            sid = src["id"]
            sname = src["name"]
            limit = max_items_per_source or int(src.get("max_items", 25))
            started = utcnow_iso()
            try:
                collector = get_collector(sid)
                items = collector.collect(max_items=limit, fetch_details=fetch_details)
                new_cnt = 0
                with _DB_WRITE_LOCK:
                    for item in items:
                        d = item.model_dump()
                        d["content_hash"] = item.content_hash()
                        if upsert_raw_item(d):
                            new_cnt += 1
                    log_crawl_run(sid, sname, len(items), new_cnt, 0, 0, "ok", started_at=started)
                return sid, {"name": sname, "fetched": len(items), "new_or_changed": new_cnt, "status": "ok"}, None
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                with _DB_WRITE_LOCK:
                    log_crawl_run(sid, sname, 0, 0, 0, 0, "error", error_msg=err, started_at=started)
                    try:
                        record_and_diagnose_failure(sid, err, sample_html=traceback.format_exc(), run_ai_diagnosis=False)
                    except Exception:
                        pass
                return sid, {"name": sname, "fetched": 0, "new_or_changed": 0, "status": "error", "error": err}, f"[{sid}] {err}"

        http_sources = [s for s in sources if s["id"] not in PLAYWRIGHT_SOURCES]
        pw_sources = [s for s in sources if s["id"] in PLAYWRIGHT_SOURCES]

        # Run lightweight HTTP/API collectors in parallel (5 workers)
        with ThreadPoolExecutor(max_workers=5) as pool:
            futs = [pool.submit(_collect_one, s) for s in http_sources]
            for fut in as_completed(futs):
                sid, info, err = fut.result()
                summary["sources"][sid] = info
                summary["total_fetched"] += info["fetched"]
                summary["total_new_or_changed"] += info["new_or_changed"]
                if err:
                    summary["errors"].append(err)

        # Run Playwright SPA collectors sequentially to keep browser memory stable
        for s in pw_sources:
            sid, info, err = _collect_one(s)
            summary["sources"][sid] = info
            summary["total_fetched"] += info["fetched"]
            summary["total_new_or_changed"] += info["new_or_changed"]
            if err:
                summary["errors"].append(err)

    # Stage 2: Parallel LLM ETL, Filtering & AI Policy Classification
    if process_with_llm:
        client = OpenCodeDeepSeekClient(model_override=model_override)
        summary["llm_mode"] = client.active_mode
        summary["llm_model"] = client.cli_model if client.active_mode == "cli" else client.api_model
        pending = get_pending_raw_items(limit=MAX_LLM_CALLS_PER_RUN * batch_size)
        if source_ids:
            pending = [r for r in pending if r["source_id"] in source_ids]

        chunks = [pending[i : i + batch_size] for i in range(0, len(pending), batch_size)]
        chunks = chunks[:MAX_LLM_CALLS_PER_RUN]
        cutoff_date = (date.today() - timedelta(days=since_days)).isoformat() if since_days else None

        def _process_chunk(chunk: List[Dict[str, Any]]):
            row_by_key = {f"{r['source_id']}:{r['external_id']}": r for r in chunk}
            accepted = 0
            rejected = 0
            try:
                normalized_list, _ = extract_batch_with_deepseek(client, chunk)
                seen_keys = set()
                with _DB_WRITE_LOCK:
                    for norm in normalized_list:
                        raw_row = row_by_key.get(norm.item_key)
                        if raw_row is None:
                            continue
                        seen_keys.add(norm.item_key)

                        if not norm.is_valid_contest:
                            mark_raw_status(raw_row["id"], "rejected", norm.rejection_reason or "Not a contest")
                            rejected += 1
                            continue

                        # Skip very old contests outside the requested 3-month window
                        if cutoff_date and norm.deadline_date and not norm.is_rolling and norm.deadline_date < cutoff_date:
                            mark_raw_status(raw_row["id"], "rejected", f"3개월 이전 마감 공고 ({norm.deadline_date})")
                            rejected += 1
                            continue

                        posters = json.loads(raw_row.get("poster_urls_json") or "[]")
                        canonical_key = find_or_make_canonical_key(norm.title, norm.organizer, norm.deadline_date)
                        upsert_contest(
                            {
                                "canonical_key": canonical_key,
                                "title": norm.title,
                                "organizer": norm.organizer,
                                "categories": norm.categories,
                                "target_audience": norm.target_audience,
                                "start_date": norm.start_date,
                                "deadline_date": norm.deadline_date,
                                "is_rolling": norm.is_rolling,
                                "prize_total_krw": norm.prize_total_krw,
                                "prize_summary": norm.prize_summary,
                                "summary_3lines": norm.summary_3lines,
                                "tags": norm.tags,
                                "apply_url": norm.apply_url or raw_row["detail_url"],
                                "poster_url": posters[0] if posters else "",
                                "confidence_score": norm.confidence_score,
                                "primary_source_id": raw_row["source_id"],
                                "primary_source_name": source_name_map.get(raw_row["source_id"], raw_row["source_id"]),
                                "ai_policy": norm.ai_policy,
                                "ai_policy_note": norm.ai_policy_note,
                            }
                        )
                        mark_raw_status(raw_row["id"], "processed")
                        accepted += 1

                    for k, raw_row in row_by_key.items():
                        if k not in seen_keys:
                            mark_raw_status(raw_row["id"], "error", "Item missing in DeepSeek batch response")
                return accepted, rejected, None
            except BudgetExceededError as exc:
                return 0, 0, str(exc)
            except Exception as exc:
                err = f"DeepSeek batch failed: {exc}"
                with _DB_WRITE_LOCK:
                    for raw_row in chunk:
                        mark_raw_status(raw_row["id"], "error", err)
                return 0, 0, err

        max_w = max(1, min(llm_workers, len(chunks))) if chunks else 1
        with ThreadPoolExecutor(max_workers=max_w) as pool:
            futs = [pool.submit(_process_chunk, ch) for ch in chunks]
            for fut in as_completed(futs):
                acc, rej, err = fut.result()
                summary["llm_batches"] += 1
                summary["total_accepted"] += acc
                summary["total_rejected"] += rej
                if err:
                    summary["errors"].append(err)

    summary["finished_at"] = utcnow_iso()
    return summary


def run_deep_analysis_batch(
    limit: int = 100,
    force: bool = False,
    workers: int = 4,
    only_open: bool = True,
    model_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Deep-analyzes open contests (detail HTML + attachments + posters) in parallel using DeepSeek V4.1 Flash."""
    init_db()
    client = OpenCodeDeepSeekClient(model_override=model_override)
    today_str = date.today().isoformat()

    with get_conn() as conn:
        where_parts = ["is_active=1"]
        if not force:
            where_parts.append("(deep_detail_json IS NULL OR deep_detail_json = '')")
        if only_open:
            where_parts.append(f"(is_rolling=1 OR deadline_date IS NULL OR deadline_date >= '{today_str}')")
        where_sql = " AND ".join(where_parts)
        rows = conn.execute(
            f"""
            SELECT id, title, organizer, apply_url, deadline_date, primary_source_id
            FROM contests
            WHERE {where_sql}
            ORDER BY
              CASE WHEN deadline_date IS NOT NULL AND deadline_date >= '{today_str}' THEN 0 ELSE 1 END,
              deadline_date ASC,
              id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    stats: Dict[str, Any] = {
        "started_at": utcnow_iso(),
        "model": client.cli_model if client.active_mode == "cli" else client.api_model,
        "targets": len(rows),
        "succeeded": 0,
        "failed": 0,
        "details": [],
    }

    def _analyze_one(r):
        cid = r["id"]
        try:
            deep, atts, meta = analyze_contest_deep(
                client=client,
                title=r["title"],
                organizer=r["organizer"],
                detail_url=r["apply_url"],
            )
            with _DB_WRITE_LOCK:
                save_contest_deep_detail(cid, deep, atts)
            return True, {
                "id": cid,
                "source": r["primary_source_id"],
                "title": r["title"],
                "sources": deep.get("analyzed_sources", []),
                "attachments_found": len(atts),
                "ai_policy": deep.get("ai_policy", ""),
                "latency_ms": meta.get("latency_ms", 0),
            }
        except Exception as exc:
            return False, {"id": cid, "source": r["primary_source_id"], "title": r["title"], "error": str(exc)[:300]}

    max_w = max(1, min(workers, len(rows))) if rows else 1
    with ThreadPoolExecutor(max_workers=max_w) as pool:
        futs = [pool.submit(_analyze_one, r) for r in rows]
        for fut in as_completed(futs):
            ok, info = fut.result()
            if ok:
                stats["succeeded"] += 1
            else:
                stats["failed"] += 1
            stats["details"].append(info)

    stats["finished_at"] = utcnow_iso()
    return stats
