from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from backend.config import DB_PATH


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS raw_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id TEXT NOT NULL,
                external_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                raw_title TEXT NOT NULL,
                detail_url TEXT NOT NULL,
                organizer_hint TEXT DEFAULT '',
                period_hint TEXT DEFAULT '',
                category_hint TEXT DEFAULT '',
                raw_body TEXT DEFAULT '',
                poster_urls_json TEXT DEFAULT '[]',
                status TEXT DEFAULT 'pending', -- pending | processed | rejected | error
                error_msg TEXT DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE(source_id, external_id)
            );

            CREATE TABLE IF NOT EXISTS contests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canonical_key TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                organizer TEXT NOT NULL,
                categories_json TEXT DEFAULT '[]',
                target_audience_json TEXT DEFAULT '[]',
                start_date TEXT,
                deadline_date TEXT,
                is_rolling INTEGER DEFAULT 0,
                prize_total_krw INTEGER,
                prize_summary TEXT DEFAULT '',
                summary_3lines_json TEXT DEFAULT '[]',
                tags_json TEXT DEFAULT '[]',
                apply_url TEXT NOT NULL,
                poster_url TEXT DEFAULT '',
                confidence_score REAL DEFAULT 0.8,
                sources_json TEXT DEFAULT '[]',
                primary_source_id TEXT NOT NULL,
                primary_source_name TEXT NOT NULL,
                attachments_json TEXT DEFAULT '[]',
                deep_detail_json TEXT DEFAULT '',
                deep_analyzed_at TEXT DEFAULT '',
                ai_policy TEXT DEFAULT 'unspecified', -- required | allowed | prohibited | unspecified
                ai_policy_note TEXT DEFAULT '',
                prize_breakdown_json TEXT DEFAULT '[]',
                eligibility_detail TEXT DEFAULT '',
                deliverable_detail TEXT DEFAULT '',
                card_description TEXT DEFAULT '',
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS crawl_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                fetched_count INTEGER DEFAULT 0,
                new_or_changed_count INTEGER DEFAULT 0,
                accepted_count INTEGER DEFAULT 0,
                rejected_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'running', -- running | ok | error
                error_msg TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS llm_usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                mode TEXT NOT NULL, -- api | cli
                model TEXT NOT NULL,
                task_type TEXT NOT NULL, -- extract | dedup | heal
                items_count INTEGER DEFAULT 1,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                latency_ms INTEGER DEFAULT 0,
                success INTEGER DEFAULT 1,
                error_msg TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS heal_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                source_id TEXT NOT NULL,
                trigger_error TEXT NOT NULL,
                diagnosis TEXT DEFAULT '',
                status TEXT DEFAULT 'pending' -- pending | diagnosed | applied | failed
            );
            """
        )
        # Safe migration for existing databases
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(contests)").fetchall()}
        if "attachments_json" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN attachments_json TEXT DEFAULT '[]'")
        if "deep_detail_json" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN deep_detail_json TEXT DEFAULT ''")
        if "deep_analyzed_at" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN deep_analyzed_at TEXT DEFAULT ''")
        if "ai_policy" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN ai_policy TEXT DEFAULT 'unspecified'")
        if "ai_policy_note" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN ai_policy_note TEXT DEFAULT ''")
        if "prize_breakdown_json" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN prize_breakdown_json TEXT DEFAULT '[]'")
        if "eligibility_detail" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN eligibility_detail TEXT DEFAULT ''")
        if "deliverable_detail" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN deliverable_detail TEXT DEFAULT ''")
        if "card_description" not in cols:
            conn.execute("ALTER TABLE contests ADD COLUMN card_description TEXT DEFAULT ''")


def upsert_raw_item(item_dict: Dict[str, Any]) -> bool:
    """Insert or update raw item. Returns True if new or content_hash changed."""
    now = utcnow_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, content_hash, status, raw_body FROM raw_items WHERE source_id=? AND external_id=?",
            (item_dict["source_id"], item_dict["external_id"]),
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO raw_items (
                    source_id, external_id, content_hash, raw_title, detail_url,
                    organizer_hint, period_hint, category_hint, raw_body, poster_urls_json,
                    status, first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    item_dict["source_id"],
                    item_dict["external_id"],
                    item_dict["content_hash"],
                    item_dict["raw_title"],
                    item_dict["detail_url"],
                    item_dict.get("organizer_hint", ""),
                    item_dict.get("period_hint", ""),
                    item_dict.get("category_hint", ""),
                    item_dict.get("raw_body", ""),
                    json.dumps(item_dict.get("poster_urls", []), ensure_ascii=False),
                    now,
                    now,
                ),
            )
            return True

        # Don't downgrade or re-queue already processed/rejected items during fast --no-details sweeps
        existing_body = row["raw_body"] or ""
        new_body = item_dict.get("raw_body", "") or ""
        if row["status"] in ("processed", "rejected") and len(new_body) <= len(existing_body):
            conn.execute("UPDATE raw_items SET last_seen_at=? WHERE id=?", (now, row["id"]))
            return False

        changed = row["content_hash"] != item_dict["content_hash"] or row["status"] == "error"
        new_status = "pending" if changed else row["status"]
        conn.execute(
            """
            UPDATE raw_items
            SET content_hash=?, raw_title=?, detail_url=?, organizer_hint=?, period_hint=?,
                category_hint=?, raw_body=?, poster_urls_json=?, status=?, last_seen_at=?
            WHERE id=?
            """,
            (
                item_dict["content_hash"],
                item_dict["raw_title"],
                item_dict["detail_url"],
                item_dict.get("organizer_hint", ""),
                item_dict.get("period_hint", ""),
                item_dict.get("category_hint", ""),
                item_dict.get("raw_body", ""),
                json.dumps(item_dict.get("poster_urls", []), ensure_ascii=False),
                new_status,
                now,
                row["id"],
            ),
        )
        return changed


def get_pending_raw_items(limit: int = 50, source_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if source_id:
            rows = conn.execute(
                "SELECT * FROM raw_items WHERE status='pending' AND source_id=? ORDER BY id DESC LIMIT ?",
                (source_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM raw_items WHERE status='pending' ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def mark_raw_status(raw_id: int, status: str, error_msg: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE raw_items SET status=?, error_msg=? WHERE id=?",
            (status, error_msg[:500], raw_id),
        )


def upsert_contest(data: Dict[str, Any]) -> int:
    now = utcnow_iso()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id, sources_json FROM contests WHERE canonical_key=?",
            (data["canonical_key"],),
        ).fetchone()
        if existing:
            sources = json.loads(existing["sources_json"] or "[]")
            new_src = {"source_id": data["primary_source_id"], "source_name": data["primary_source_name"], "url": data["apply_url"]}
            if not any(s.get("source_id") == new_src["source_id"] and s.get("url") == new_src["url"] for s in sources):
                sources.append(new_src)
            conn.execute(
                """
                UPDATE contests
                SET title=?, organizer=?, categories_json=?, target_audience_json=?,
                    start_date=?, deadline_date=?, is_rolling=?, prize_total_krw=?,
                    prize_summary=?, summary_3lines_json=?, tags_json=?, apply_url=?,
                    poster_url=?, confidence_score=?, sources_json=?,
                    ai_policy=CASE WHEN ? != 'unspecified' THEN ? ELSE ai_policy END,
                    ai_policy_note=CASE WHEN ? != '' THEN ? ELSE ai_policy_note END,
                    updated_at=?
                WHERE id=?
                """,
                (
                    data["title"],
                    data["organizer"],
                    json.dumps(data.get("categories", []), ensure_ascii=False),
                    json.dumps(data.get("target_audience", []), ensure_ascii=False),
                    data.get("start_date"),
                    data.get("deadline_date"),
                    1 if data.get("is_rolling") else 0,
                    data.get("prize_total_krw"),
                    data.get("prize_summary", ""),
                    json.dumps(data.get("summary_3lines", []), ensure_ascii=False),
                    json.dumps(data.get("tags", []), ensure_ascii=False),
                    data["apply_url"],
                    data.get("poster_url", ""),
                    data.get("confidence_score", 0.8),
                    json.dumps(sources, ensure_ascii=False),
                    data.get("ai_policy", "unspecified"),
                    data.get("ai_policy", "unspecified"),
                    data.get("ai_policy_note", ""),
                    data.get("ai_policy_note", ""),
                    now,
                    existing["id"],
                ),
            )
            return existing["id"]
        else:
            sources = [{"source_id": data["primary_source_id"], "source_name": data["primary_source_name"], "url": data["apply_url"]}]
            cur = conn.execute(
                """
                INSERT INTO contests (
                    canonical_key, title, organizer, categories_json, target_audience_json,
                    start_date, deadline_date, is_rolling, prize_total_krw, prize_summary,
                    summary_3lines_json, tags_json, apply_url, poster_url, confidence_score,
                    sources_json, primary_source_id, primary_source_name,
                    ai_policy, ai_policy_note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["canonical_key"],
                    data["title"],
                    data["organizer"],
                    json.dumps(data.get("categories", []), ensure_ascii=False),
                    json.dumps(data.get("target_audience", []), ensure_ascii=False),
                    data.get("start_date"),
                    data.get("deadline_date"),
                    1 if data.get("is_rolling") else 0,
                    data.get("prize_total_krw"),
                    data.get("prize_summary", ""),
                    json.dumps(data.get("summary_3lines", []), ensure_ascii=False),
                    json.dumps(data.get("tags", []), ensure_ascii=False),
                    data["apply_url"],
                    data.get("poster_url", ""),
                    data.get("confidence_score", 0.8),
                    json.dumps(sources, ensure_ascii=False),
                    data["primary_source_id"],
                    data["primary_source_name"],
                    data.get("ai_policy", "unspecified"),
                    data.get("ai_policy_note", ""),
                    now,
                    now,
                ),
            )
            return cur.lastrowid


def log_crawl_run(source_id: str, source_name: str, fetched: int, new_cnt: int, accepted: int, rejected: int, status: str, error_msg: str = "", started_at: Optional[str] = None) -> None:
    now = utcnow_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO crawl_runs (
                source_id, source_name, started_at, finished_at,
                fetched_count, new_or_changed_count, accepted_count, rejected_count, status, error_msg
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (source_id, source_name, started_at or now, now, fetched, new_cnt, accepted, rejected, status, error_msg[:500]),
        )


def log_llm_usage(mode: str, model: str, task_type: str, items_count: int, input_tokens: int, output_tokens: int, latency_ms: int, success: bool, error_msg: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO llm_usage_logs (
                created_at, mode, model, task_type, items_count,
                input_tokens, output_tokens, latency_ms, success, error_msg
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (utcnow_iso(), mode, model, task_type, items_count, input_tokens, output_tokens, latency_ms, 1 if success else 0, error_msg[:500]),
        )


def get_today_token_usage() -> int:
    today_prefix = utcnow_iso()[:10]
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total FROM llm_usage_logs WHERE created_at LIKE ?",
            (f"{today_prefix}%",),
        ).fetchone()
        return int(row["total"]) if row else 0


def save_contest_deep_detail(
    contest_id: int,
    deep_detail: Dict[str, Any],
    attachments: Optional[List[Dict[str, Any]]] = None,
) -> None:
    now = utcnow_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT attachments_json, summary_3lines_json FROM contests WHERE id=?", (contest_id,)).fetchone()
        if not row:
            return
        existing_atts = json.loads(row["attachments_json"] or "[]")
        merged_atts = attachments if attachments is not None else existing_atts
        if attachments and existing_atts:
            seen = {a.get("name") for a in existing_atts}
            merged_atts = list(existing_atts) + [a for a in attachments if a.get("name") not in seen]

        highlights = deep_detail.get("key_highlights")
        summary_json = (
            json.dumps(highlights[:3], ensure_ascii=False)
            if isinstance(highlights, list) and len(highlights) >= 2
            else row["summary_3lines_json"]
        )
        ai_pol = deep_detail.get("ai_policy")
        ai_note = deep_detail.get("ai_policy_note") or ""
        pb_list = deep_detail.get("prizes") if isinstance(deep_detail.get("prizes"), list) else []
        pb_json = json.dumps(pb_list[:8], ensure_ascii=False)
        elig_short = (deep_detail.get("eligibility_short") or "").strip()
        if not elig_short and isinstance(deep_detail.get("eligibility"), list) and deep_detail["eligibility"]:
            elig_short = " · ".join(str(x).strip() for x in deep_detail["eligibility"][:2] if str(x).strip())[:180]
        deliv_short = (deep_detail.get("deliverable") or "").strip()[:200]
        if ai_pol in ("required", "allowed", "prohibited", "unspecified"):
            conn.execute(
                """
                UPDATE contests
                SET deep_detail_json=?, deep_analyzed_at=?, attachments_json=?, summary_3lines_json=?,
                    ai_policy=?, ai_policy_note=?,
                    prize_breakdown_json=CASE WHEN ? != '[]' THEN ? ELSE prize_breakdown_json END,
                    eligibility_detail=CASE WHEN ? != '' THEN ? ELSE eligibility_detail END,
                    deliverable_detail=CASE WHEN ? != '' THEN ? ELSE deliverable_detail END,
                    updated_at=?
                WHERE id=?
                """,
                (
                    json.dumps(deep_detail, ensure_ascii=False),
                    now,
                    json.dumps(merged_atts, ensure_ascii=False),
                    summary_json,
                    ai_pol,
                    ai_note[:300],
                    pb_json, pb_json,
                    elig_short, elig_short,
                    deliv_short, deliv_short,
                    now,
                    contest_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE contests
                SET deep_detail_json=?, deep_analyzed_at=?, attachments_json=?, summary_3lines_json=?,
                    prize_breakdown_json=CASE WHEN ? != '[]' THEN ? ELSE prize_breakdown_json END,
                    eligibility_detail=CASE WHEN ? != '' THEN ? ELSE eligibility_detail END,
                    deliverable_detail=CASE WHEN ? != '' THEN ? ELSE deliverable_detail END,
                    updated_at=?
                WHERE id=?
                """,
                (
                    json.dumps(deep_detail, ensure_ascii=False),
                    now,
                    json.dumps(merged_atts, ensure_ascii=False),
                    summary_json,
                    pb_json, pb_json,
                    elig_short, elig_short,
                    deliv_short, deliv_short,
                    now,
                    contest_id,
                ),
            )


def update_contest_ai_policy(contest_id: int, ai_policy: str, ai_policy_note: str) -> None:
    if ai_policy not in ("required", "allowed", "prohibited", "unspecified"):
        ai_policy = "unspecified"
    with get_conn() as conn:
        conn.execute(
            "UPDATE contests SET ai_policy=?, ai_policy_note=?, updated_at=? WHERE id=?",
            (ai_policy, (ai_policy_note or "")[:300], utcnow_iso(), contest_id),
        )


def update_contest_card_specs(
    contest_id: int,
    prize_breakdown: Optional[List[Dict[str, Any]]] = None,
    eligibility_detail: str = "",
    deliverable_detail: str = "",
    prize_summary: str = "",
    card_description: str = "",
) -> None:
    now = utcnow_iso()
    pb_json = json.dumps(prize_breakdown or [], ensure_ascii=False)
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE contests
            SET prize_breakdown_json = CASE WHEN ? != '[]' THEN ? ELSE prize_breakdown_json END,
                eligibility_detail = CASE WHEN ? != '' THEN ? ELSE eligibility_detail END,
                deliverable_detail = CASE WHEN ? != '' THEN ? ELSE deliverable_detail END,
                prize_summary = CASE WHEN ? != '' THEN ? ELSE prize_summary END,
                card_description = CASE WHEN ? != '' THEN ? ELSE card_description END,
                updated_at = ?
            WHERE id = ?
            """,
            (
                pb_json, pb_json,
                eligibility_detail[:240], eligibility_detail[:240],
                deliverable_detail[:240], deliverable_detail[:240],
                prize_summary[:180], prize_summary[:180],
                card_description[:360], card_description[:360],
                now,
                contest_id,
            ),
        )

