from __future__ import annotations

import json
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.config import AUTO_GIT_PUSH, BASE_DIR
from backend.database import get_conn, init_db
from backend.worker.pipeline import load_sources_config

DOCS_DIR = BASE_DIR / "docs"
FRONTEND_INDEX = BASE_DIR / "frontend" / "index.html"

SOURCE_GROUPS = [
    ("공공 · 창업 · 지원", ["kstartup", "bizinfo", "sotong", "culture", "kocca", "seoul_mediahub", "seoul_project", "scas", "datagokr"]),
    ("IT · AI · 해커톤", ["hola", "onoffmix", "devpost", "dacon", "eventus", "kaggle"]),
    ("디자인 · 크리에이티브", ["loud", "jungle"]),
    ("종합 공모전 포털", ["wevity", "thinkyou", "contestkorea", "linkareer", "spectory", "campuspick", "detizen", "thinkcontest"]),
]


def _calc_dday(deadline_str: Optional[str], is_rolling: bool) -> Optional[int]:
    if is_rolling or not deadline_str:
        return None
    try:
        d = datetime.strptime(deadline_str[:10], "%Y-%m-%d").date()
        return (d - date.today()).days
    except Exception:
        return None


def _row_to_static_item(row: Any, today_new_ids: set[int]) -> Dict[str, Any]:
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

    # Compact deep_detail for fast mobile loading on GitHub Pages
    compact_deep = None
    if deep_detail:
        compact_deep = {
            "overview": deep_detail.get("overview", ""),
            "eligibility": deep_detail.get("eligibility", [])[:6],
            "exclusions": deep_detail.get("exclusions", [])[:5],
            "schedule": deep_detail.get("schedule", [])[:6],
            "prizes": deep_detail.get("prizes", [])[:8],
            "evaluation_criteria": deep_detail.get("evaluation_criteria", [])[:6],
            "required_documents": deep_detail.get("required_documents", [])[:6],
            "how_to_apply": deep_detail.get("how_to_apply", ""),
            "contact": deep_detail.get("contact", ""),
            "tips_and_warnings": deep_detail.get("tips_and_warnings", [])[:5],
            "analyzed_sources": deep_detail.get("analyzed_sources", [])[:4],
            "analyzed_model": deep_detail.get("analyzed_model", "DeepSeek V4.1"),
        }

    return {
        "id": d["id"],
        "is_new_today": d["id"] in today_new_ids,
        "title": d["title"],
        "organizer": d["organizer"],
        "categories": json.loads(d.get("categories_json") or "[]"),
        "target_audience": json.loads(d.get("target_audience_json") or "[]"),
        "deadline_date": d.get("deadline_date"),
        "dday": _calc_dday(d.get("deadline_date"), is_rolling),
        "is_rolling": is_rolling,
        "prize_total_krw": d.get("prize_total_krw"),
        "prize_summary": d.get("prize_summary") or "",
        "prize_breakdown": prize_breakdown[:5],
        "eligibility_detail": eligibility_detail,
        "deliverable_detail": deliverable_detail,
        "card_description": card_description,
        "summary_3lines": summary_3lines[:3],
        "tags": json.loads(d.get("tags_json") or "[]")[:5],
        "apply_url": d["apply_url"],
        "primary_source_id": d["primary_source_id"],
        "primary_source_name": d["primary_source_name"],
        "attachments": json.loads(d.get("attachments_json") or "[]")[:5],
        "deep_detail": compact_deep,
        "ai_policy": d.get("ai_policy") or "unspecified",
        "ai_policy_note": d.get("ai_policy_note") or "",
        "updated_at": d["updated_at"],
    }


def _build_static_html() -> str:
    """
    Build a mobile-friendly standalone static version of Contest Radar for GitHub Pages (`docs/index.html`)
    that loads `./data.json` entirely client-side with zero backend needed.
    """
    return """<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>공모전 레이더 — 매일 자동 업데이트 AI 공모전 탐색</title>
  <link rel="stylesheet" as="style" crossorigin href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable.min.css" />
  <style>
    :root {
      --bg: #f8fafc; --surface: #ffffff; --surface-subtle: #f1f5f9;
      --border: #e2e8f0; --border-strong: #cbd5e1;
      --ink: #0f172a; --ink-secondary: #475569; --ink-muted: #64748b;
      --accent: #2563eb; --accent-soft: #eff6ff; --accent-border: #bfdbfe;
      --urgent-bg: #fef2f2; --urgent-fg: #dc2626;
      --open-bg: #ecfdf5; --open-fg: #059669;
      --closed-bg: #f1f5f9; --closed-fg: #64748b;
      --prize-bg: #fffbeb; --prize-fg: #b45309;
      --new-bg: #fef3c7; --new-fg: #92400e;
      --radius-lg: 14px; --radius-md: 10px;
    }
    [data-theme="dark"] {
      --bg: #0b0f19; --surface: #111827; --surface-subtle: #1e293b;
      --border: #1f2937; --border-strong: #374151;
      --ink: #f8fafc; --ink-secondary: #cbd5e1; --ink-muted: #94a3b8;
      --accent: #60a5fa; --accent-soft: rgba(59,130,246,0.14); --accent-border: rgba(96,165,250,0.3);
      --urgent-bg: rgba(239,68,68,0.15); --urgent-fg: #f87171;
      --open-bg: rgba(16,185,129,0.15); --open-fg: #34d399;
      --closed-bg: #1e293b; --closed-fg: #94a3b8;
      --prize-bg: rgba(245,158,11,0.15); --prize-fg: #fbbf24;
      --new-bg: rgba(245,158,11,0.22); --new-fg: #fcd34d;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: "Pretendard Variable", Pretendard, -apple-system, BlinkMacSystemFont, sans-serif;
      background: var(--bg); color: var(--ink); line-height: 1.55;
      -webkit-font-smoothing: antialiased;
    }
    header {
      position: sticky; top: 0; z-index: 30;
      background: color-mix(in srgb, var(--surface) 88%, transparent);
      backdrop-filter: blur(12px); border-bottom: 1px solid var(--border);
    }
    .header-inner {
      max-width: 1200px; margin: 0 auto; padding: 12px 18px;
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
    }
    .brand { display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 16px; letter-spacing: -0.02em; }
    .brand-dot { width: 28px; height: 28px; border-radius: 8px; background: var(--accent); color: #fff; display: grid; place-items: center; font-size: 13px; }
    .updated-badge { font-size: 12px; color: var(--ink-muted); font-weight: 500; }
    .icon-btn {
      height: 34px; padding: 0 12px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink); font-size: 12.5px; font-weight: 600; cursor: pointer;
    }

    /* Top Slim Clickable Sources Strip + Expandable 4-Group Directory (시안 C — Bold Bookends) */
    .source-bar-wrap {
      background: var(--surface); border-bottom: 1.5px solid var(--border-strong);
    }
    .source-bar-inner {
      max-width: 1200px; margin: 0 auto; padding: 9px 18px;
      display: flex; align-items: center; gap: 10px;
    }
    .source-bar-title {
      display: inline-flex; align-items: center; gap: 6px;
      font-size: 11.5px; font-weight: 800; color: #ffffff;
      background: #0f172a; padding: 5px 11px; border-radius: 8px;
      white-space: nowrap; flex-shrink: 0; letter-spacing: -0.01em;
    }
    [data-theme="dark"] .source-bar-title { background: #1e293b; border: 1px solid var(--border-strong); }
    .source-live-dot {
      width: 7px; height: 7px; border-radius: 50%; background: #10b981;
      box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.32);
    }
    .source-strip {
      flex: 1; display: flex; align-items: center; gap: 6px;
      overflow-x: auto; scrollbar-width: none; -ms-overflow-style: none;
      padding: 1px 0;
    }
    .source-strip::-webkit-scrollbar { display: none; }
    .src-link-pill {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 4px 9px; border-radius: 7px; border: 1px solid var(--border-strong);
      background: var(--bg); color: var(--ink);
      font-size: 12px; font-weight: 700; text-decoration: none; white-space: nowrap; flex-shrink: 0;
      transition: border-color 0.15s ease, color 0.15s ease, background 0.15s ease, transform 0.12s ease;
    }
    .src-link-pill:hover {
      border-color: var(--accent); color: var(--accent); background: var(--accent-soft); transform: translateY(-1px);
    }
    .src-link-pill .cnt {
      font-size: 10.5px; color: var(--ink-secondary); font-weight: 800;
      background: var(--surface-subtle); padding: 1px 5px; border-radius: 4px;
    }
    .src-link-pill:hover .cnt { background: rgba(37, 99, 235, 0.14); color: var(--accent); }
    .src-link-pill .arr { color: var(--accent); font-weight: 800; }
    .src-expand-btn {
      height: 29px; padding: 0 12px; border-radius: 8px;
      border: none; background: var(--accent); color: #ffffff;
      font-size: 11.5px; font-weight: 800; cursor: pointer; white-space: nowrap; flex-shrink: 0;
      transition: opacity 0.15s ease;
    }
    .src-expand-btn:hover { opacity: 0.9; }
    .source-drawer {
      display: none; border-top: 1px solid var(--border); background: var(--bg);
    }
    .source-drawer.open { display: block; }
    .source-drawer-inner {
      max-width: 1200px; margin: 0 auto; padding: 16px 18px 18px;
      display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 14px;
    }
    .src-group-box {
      background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px;
    }
    .src-group-head {
      font-size: 12px; font-weight: 800; color: var(--ink); margin-bottom: 8px;
      display: flex; justify-content: space-between; align-items: center;
    }
    .src-group-head span { font-size: 11px; color: var(--ink-muted); font-weight: 600; }
    .src-group-list { display: flex; flex-direction: column; gap: 5px; }
    .src-dir-item {
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
      padding: 5px 8px; border-radius: 8px; text-decoration: none;
      color: var(--ink-secondary); font-size: 12.5px; font-weight: 600;
      transition: background 0.12s ease, color 0.12s ease;
    }
    .src-dir-item:hover { background: var(--accent-soft); color: var(--accent); }
    .src-dir-meta { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: var(--ink-muted); white-space: nowrap; }
    .src-dir-item:hover .src-dir-meta { color: var(--accent); }
    main { max-width: 1200px; margin: 0 auto; padding: 18px 18px 64px; }
    .hero {
      display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between;
      gap: 14px 20px; margin-bottom: 16px;
    }
    .hero-main { flex: 1 1 360px; }
    .hero h1 { font-size: clamp(22px, 3vw, 27px); font-weight: 800; letter-spacing: -0.03em; margin-bottom: 5px; }
    .hero-sub { font-size: 13px; color: var(--ink-secondary); margin-bottom: 9px; }
    .hero-stats { display: flex; flex-wrap: wrap; gap: 14px; font-size: 13px; color: var(--ink-muted); margin-bottom: 0; }
    .hero-stats strong { color: var(--ink); font-weight: 800; margin-left: 4px; }

    @keyframes statusPulse {
      0%, 100% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.55); }
      60% { box-shadow: 0 0 0 7px rgba(16, 185, 129, 0); }
    }
    @keyframes statusPulseWarn {
      0%, 100% { box-shadow: 0 0 0 0 rgba(245, 158, 11, 0.55); }
      60% { box-shadow: 0 0 0 7px rgba(245, 158, 11, 0); }
    }
    .today-card {
      display: flex; align-items: center; gap: 14px;
      padding: 11px 16px 11px 11px; border-radius: 16px;
      border: 2px solid var(--border); background: var(--surface);
      flex-shrink: 0; position: relative;
      transition: transform 0.18s ease, box-shadow 0.18s ease;
    }
    .today-card.is-done {
      border-color: #10b981;
      background: linear-gradient(135deg, #ffffff 0%, #ecfdf5 100%);
      box-shadow: 0 10px 26px -8px rgba(16, 185, 129, 0.28), 0 2px 6px rgba(15, 23, 42, 0.04);
    }
    .today-card.is-pending {
      border-color: #f59e0b;
      background: linear-gradient(135deg, #ffffff 0%, #fffbeb 100%);
      box-shadow: 0 10px 26px -8px rgba(245, 158, 11, 0.3), 0 2px 6px rgba(15, 23, 42, 0.04);
    }
    [data-theme="dark"] .today-card.is-done {
      background: linear-gradient(135deg, #0f1f1c 0%, #0b2921 100%);
      border-color: rgba(52, 211, 153, 0.65);
      box-shadow: 0 10px 28px -8px rgba(16, 185, 129, 0.32);
    }
    [data-theme="dark"] .today-card.is-pending {
      background: linear-gradient(135deg, #1f190f 0%, #2b1d0b 100%);
      border-color: rgba(251, 191, 36, 0.65);
      box-shadow: 0 10px 28px -8px rgba(245, 158, 11, 0.3);
    }
    .today-cal {
      width: 62px; min-height: 68px; border-radius: 12px;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      padding: 6px 4px; color: #ffffff; flex-shrink: 0;
      box-shadow: inset 0 1px 0 rgba(255,255,255,0.25);
    }
    .today-card.is-done .today-cal {
      background: linear-gradient(155deg, #10b981 0%, #047857 100%);
    }
    .today-card.is-pending .today-cal {
      background: linear-gradient(155deg, #f59e0b 0%, #d97706 100%);
    }
    .today-cal-ym { font-size: 10px; font-weight: 700; opacity: 0.88; letter-spacing: 0.02em; line-height: 1; }
    .today-cal-day { font-size: 25px; font-weight: 900; letter-spacing: -0.04em; line-height: 1.08; margin: 2px 0 1px; }
    .today-cal-wd { font-size: 10.5px; font-weight: 700; opacity: 0.92; line-height: 1; }
    .today-info { display: flex; flex-direction: column; gap: 4px; min-width: 178px; }
    .today-eyebrow {
      font-size: 11px; font-weight: 700; color: var(--ink-muted); letter-spacing: -0.01em;
    }
    .today-headline {
      display: flex; align-items: center; gap: 8px;
      font-size: 18px; font-weight: 900; letter-spacing: -0.03em; line-height: 1.2; white-space: nowrap;
    }
    .today-card.is-done .today-headline { color: #047857; }
    .today-card.is-pending .today-headline { color: #b45309; }
    [data-theme="dark"] .today-card.is-done .today-headline { color: #34d399; }
    [data-theme="dark"] .today-card.is-pending .today-headline { color: #fbbf24; }
    .today-pulse-dot {
      width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0;
    }
    .today-card.is-done .today-pulse-dot {
      background: #10b981; animation: statusPulse 2.2s infinite;
    }
    .today-card.is-pending .today-pulse-dot {
      background: #f59e0b; animation: statusPulseWarn 2.2s infinite;
    }
    .today-subrow {
      display: flex; align-items: center; gap: 7px; flex-wrap: wrap;
      font-size: 12px; color: var(--ink-secondary); font-weight: 600; margin-top: 1px;
    }
    .today-new-chip {
      display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px;
      font-size: 11.5px; font-weight: 800; background: #059669; color: #ffffff;
    }
    .today-pending-chip {
      display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px;
      font-size: 11px; font-weight: 700; background: rgba(245,158,11,0.16); color: #b45309;
    }
    [data-theme="dark"] .today-pending-chip { color: #fcd34d; }
    @media (max-width: 720px) { .today-card { width: 100%; } }

    .toolbar {
      display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
      background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
      padding: 12px 14px; margin-bottom: 14px;
    }
    .toolbar input[type="text"] {
      flex: 1 1 220px; height: 38px; border: 1px solid var(--border); border-radius: 9px;
      padding: 0 12px; font-size: 13.5px; background: var(--surface-subtle); color: var(--ink); outline: none;
    }
    .toolbar select {
      height: 38px; border: 1px solid var(--border); border-radius: 9px; padding: 0 10px;
      font-size: 13px; background: var(--surface); color: var(--ink);
    }
    .toggle-pill {
      display: inline-flex; align-items: center; gap: 6px; height: 38px; padding: 0 12px;
      border-radius: 9px; border: 1px solid var(--border); background: var(--surface);
      font-size: 12.5px; font-weight: 600; cursor: pointer; user-select: none;
    }
    .toggle-pill input { accent-color: var(--accent); width: 15px; height: 15px; }

    /* 2-Column Dashboard Filter Board (시안 C — Linear Style) */
    .filter-board {
      display: grid; grid-template-columns: 1fr auto; gap: 12px; align-items: stretch;
      margin-bottom: 14px;
    }
    @media (max-width: 820px) { .filter-board { grid-template-columns: 1fr; } }
    .filter-left-card {
      background: var(--surface); border: 1.5px solid var(--border); border-radius: 13px;
      padding: 11px 13px; display: flex; flex-direction: column; gap: 9px; justify-content: center;
    }
    .ai-seg-group {
      display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px;
      background: var(--surface-subtle); padding: 4px; border-radius: 10px; width: fit-content;
    }
    .ai-seg-btn {
      height: 29px; padding: 0 11px; border-radius: 7px; border: none;
      background: transparent; font-size: 12px; font-weight: 700; cursor: pointer;
      color: var(--ink-secondary); transition: all 0.14s ease;
    }
    .ai-seg-btn:hover { background: color-mix(in srgb, var(--surface) 60%, transparent); }
    .ai-seg-btn.t-usable { color: var(--accent); }
    .ai-seg-btn.t-req { color: #7c3aed; }
    .ai-seg-btn.t-allow { color: #059669; }
    .ai-seg-btn.t-prohib { color: #dc2626; }
    [data-theme="dark"] .ai-seg-btn.t-req { color: #c4b5fd; }
    [data-theme="dark"] .ai-seg-btn.t-allow { color: #34d399; }
    [data-theme="dark"] .ai-seg-btn.t-prohib { color: #f87171; }
    .ai-seg-btn.active {
      background: var(--surface); color: var(--ink); font-weight: 800;
      box-shadow: 0 1px 4px rgba(15, 23, 42, 0.12);
    }
    .ai-seg-btn.active-usable { background: var(--accent); color: #fff; font-weight: 800; }
    .ai-seg-btn.active-req { background: #6d28d9; color: #fff; font-weight: 800; }
    .ai-seg-btn.active-allow { background: #059669; color: #fff; font-weight: 800; }
    .ai-seg-btn.active-prohib { background: #dc2626; color: #fff; font-weight: 800; }

    .cat-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .cat-btn {
      height: 28px; padding: 0 10px; border-radius: 7px;
      border: 1px solid var(--border-strong); background: var(--surface);
      color: var(--ink-secondary); font-size: 12px; font-weight: 700; cursor: pointer;
      transition: all 0.12s ease;
    }
    .cat-btn:hover { border-color: var(--ink); color: var(--ink); }
    .cat-btn.active { background: var(--ink); color: var(--surface); border-color: var(--ink); }

    .days-control-card {
      background: linear-gradient(155deg, var(--accent-soft) 0%, var(--surface) 100%);
      border: 1.5px solid var(--accent-border); border-radius: 13px;
      padding: 11px 15px; display: flex; flex-direction: column; justify-content: center; gap: 7px;
      min-width: 224px;
    }
    .days-card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .days-label { font-size: 12px; font-weight: 800; color: var(--accent); white-space: nowrap; }
    .days-badge {
      display: inline-flex; align-items: center; justify-content: center; min-width: 58px;
      padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 900;
      background: var(--accent); color: #ffffff; white-space: nowrap;
    }
    .days-range { width: 100%; height: 6px; accent-color: var(--accent); cursor: pointer; }
    .days-presets { display: flex; gap: 5px; }
    .days-preset {
      flex: 1; height: 24px; padding: 0 6px; border-radius: 6px; border: 1px solid var(--accent-border);
      background: var(--surface); color: var(--accent); font-size: 11px; font-weight: 700; cursor: pointer;
    }
    .days-preset.active { background: var(--accent); border-color: var(--accent); color: #fff; }

    .chip-row { display: flex; flex-wrap: wrap; gap: 7px; align-items: center; margin-bottom: 12px; }
    .chip-label { font-size: 12px; font-weight: 700; color: var(--ink-muted); margin-right: 4px; }
    .chip {
      height: 31px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink-secondary); font-size: 12.5px; font-weight: 600; cursor: pointer;
    }
    .chip.active { background: var(--ink); color: var(--surface); border-color: var(--ink); }
    .chip.active-req { background: #6d28d9; color: #fff; border-color: #6d28d9; }
    .chip.active-allow { background: #059669; color: #fff; border-color: #059669; }
    .chip.active-usable { background: var(--accent); color: #fff; border-color: var(--accent); }
    .chip.active-prohib { background: #dc2626; color: #fff; border-color: #dc2626; }

    .result-bar { display: flex; justify-content: space-between; font-size: 13px; color: var(--ink-muted); margin: 14px 0 12px; }
    .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 16px; }
    .card {
      background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
      padding: 18px 20px; display: flex; flex-direction: column; gap: 11px; cursor: pointer;
      transition: transform 0.15s ease, border-color 0.15s ease;
    }
    .card:hover { transform: translateY(-2px); border-color: var(--border-strong); }
    .card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .source-label { font-size: 12px; font-weight: 600; color: var(--ink-muted); }
    .dday { font-size: 11.5px; font-weight: 700; padding: 2px 9px; border-radius: 999px; white-space: nowrap; }
    .dday-urgent { background: var(--urgent-bg); color: var(--urgent-fg); }
    .dday-open { background: var(--open-bg); color: var(--open-fg); }
    .dday-closed { background: var(--closed-bg); color: var(--closed-fg); }
    .card-title { font-size: 16px; font-weight: 700; line-height: 1.4; letter-spacing: -0.02em; }
    .card-org { font-size: 12.5px; color: var(--ink-muted); }
    .card-desc {
      font-size: 13px; color: var(--ink-secondary); line-height: 1.56; word-break: keep-all;
      display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
    }
    .card-specs {
      background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px;
      padding: 10px 12px; display: flex; flex-direction: column; gap: 7px; font-size: 12.5px;
    }
    .spec-row { display: grid; grid-template-columns: 42px 1fr; gap: 8px; align-items: start; }
    .spec-key {
      display: inline-flex; align-items: center; justify-content: center; height: 20px;
      border-radius: 5px; font-size: 11px; font-weight: 700; margin-top: 1px;
    }
    .spec-key-make { background: var(--open-bg); color: var(--open-fg); }
    .spec-key-prize { background: var(--prize-bg); color: var(--prize-fg); }
    .spec-key-elig { background: var(--accent-soft); color: var(--accent); }
    .spec-val { color: var(--ink); font-weight: 500; word-break: keep-all; }
    .spec-clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .prize-list { display: flex; flex-wrap: wrap; gap: 4px 6px; }
    .prize-chip {
      display: inline-flex; gap: 4px; padding: 2px 7px; border-radius: 6px;
      background: var(--surface); border: 1px solid var(--border); font-size: 11.5px; color: var(--ink-secondary);
    }
    .prize-chip strong { color: var(--prize-fg); font-weight: 700; }

    .card-pills { display: flex; flex-wrap: wrap; gap: 6px; }
    .pill { font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 6px; }
    .pill-new { background: var(--new-bg); color: var(--new-fg); }
    .pill-req { background: rgba(124,58,237,0.12); color: #7c3aed; }
    .pill-allow { background: var(--open-bg); color: var(--open-fg); }
    .pill-prohib { background: var(--urgent-bg); color: var(--urgent-fg); }
    .pill-cat { background: var(--surface-subtle); color: var(--ink-secondary); font-weight: 600; }
    .card-foot {
      margin-top: auto; padding-top: 10px; border-top: 1px solid var(--border);
      display: flex; justify-content: space-between; font-size: 12px; color: var(--ink-muted);
    }
    .card-foot .go { color: var(--accent); font-weight: 700; }
    .load-more { text-align: center; margin-top: 22px; font-size: 13px; color: var(--ink-muted); min-height: 28px; }
    .scroll-top-btn {
      position: fixed; right: 20px; bottom: 22px; z-index: 40;
      width: 42px; height: 42px; border-radius: 50%;
      border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink);
      font-size: 16px; font-weight: 800; cursor: pointer;
      box-shadow: 0 6px 18px rgba(15,23,42,0.14);
      display: none; align-items: center; justify-content: center;
    }
    .scroll-top-btn.show { display: flex; }
    .scroll-top-btn:hover { background: var(--accent); color: #fff; border-color: var(--accent); }
    .btn {
      height: 40px; padding: 0 22px; border-radius: 10px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink); font-size: 13.5px; font-weight: 700; cursor: pointer;
    }
    .btn-primary { background: var(--accent); color: #fff; border-color: var(--accent); text-decoration: none; display: inline-flex; align-items: center; }

    /* Modal */
    .backdrop {
      position: fixed; inset: 0; z-index: 60; background: rgba(15,23,42,0.55);
      display: none; align-items: center; justify-content: center; padding: 14px;
    }
    .backdrop.open { display: flex; }
    .modal {
      width: 100%; max-width: 720px; max-height: 90vh; overflow-y: auto;
      background: var(--surface); border: 1px solid var(--border); border-radius: 18px; padding: 24px;
    }
    .modal h2 { font-size: 19px; font-weight: 800; line-height: 1.38; margin: 10px 0; }
    .meta-grid {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px;
      background: var(--surface-subtle); border-radius: 10px; padding: 12px 14px; margin: 12px 0;
    }
    .meta-grid .k { font-size: 11px; font-weight: 700; color: var(--ink-muted); }
    .meta-grid .v { font-size: 13px; font-weight: 600; margin-top: 2px; }
    .box {
      border: 1px solid var(--border); border-radius: 10px; padding: 13px 15px; margin: 10px 0;
      font-size: 13px; color: var(--ink-secondary);
    }
    .box h4 { font-size: 13px; color: var(--ink); margin-bottom: 7px; }
    .box ul { padding-left: 18px; }
    .box li { margin-bottom: 4px; }
    .mini-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; }
    .mini-tbl td { padding: 6px 8px; border-bottom: 1px solid var(--border); }
    .mini-tbl tr:last-child td { border-bottom: none; }
    .modal-foot { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
  </style>
</head>
<body>
  <header>
    <div class="header-inner">
      <div class="brand"><span class="brand-dot">R</span>공모전 레이더</div>
      <div style="display:flex;align-items:center;gap:10px;">
        <span class="updated-badge" id="updatedAt">불러오는 중...</span>
        <button class="icon-btn" onclick="toggleTheme()">테마</button>
      </div>
    </div>
  </header>

  <section class="source-bar-wrap" aria-label="수집 출처 사이트 목록">
    <div class="source-bar-inner">
      <span class="source-bar-title" id="sourceBarTitle"><span class="source-live-dot"></span>LIVE 25곳</span>
      <div class="source-strip" id="sourceStrip"></div>
      <button type="button" class="src-expand-btn" id="sourceExpandBtn" onclick="toggleSourceDrawer()">전체 목록 ▾</button>
    </div>
    <div class="source-drawer" id="sourceDrawer">
      <div class="source-drawer-inner" id="sourceDrawerGrid"></div>
    </div>
  </section>

  <main>
    <section class="hero">
      <div class="hero-main">
        <h1>공모전 · 지원사업 통합 탐색</h1>
        <p class="hero-sub">25개 공공·IT·AI·디자인 포털에서 매일 오전 8시 자동 수집하고 DeepSeek V4.1이 문서까지 분석합니다.</p>
        <div class="hero-stats" id="heroStats"></div>
      </div>
      <div id="todayBanner" class="today-card"></div>
    </section>

    <div class="toolbar">
      <input type="text" id="qInput" placeholder="제목, 주최기관, 제작물, 자격, 키워드 검색..." oninput="renderList(false)" />
      <select id="sourceSel" onchange="renderList(false)"><option value="">전체 출처</option></select>
      <select id="sortSel" onchange="renderList(false)">
        <option value="deadline">마감 임박순 (여유일 이후)</option>
        <option value="deadline_desc">마감 여유순 (기간 긴 순)</option>
        <option value="new">오늘 신규 우선</option>
        <option value="prize">상금 높은순</option>
      </select>
      <label class="toggle-pill"><input type="checkbox" id="openOnly" checked onchange="renderList(false)" />진행중만</label>
    </div>

    <div class="filter-board">
      <div class="filter-left-card">
        <div class="ai-seg-group" id="aiChips"></div>
        <div class="cat-row" id="catChips"></div>
      </div>
      <div class="days-control-card" title="마감까지 최소 남은 일수 (0~60일 직접 조절)">
        <div class="days-card-head">
          <span class="days-label">참여 준비 여유</span>
          <span class="days-badge" id="minDaysBadge">D-10+</span>
        </div>
        <input type="range" id="minDaysSlider" class="days-range" min="0" max="60" step="1" value="10" oninput="setMinDays(this.value)" />
        <div class="days-presets" id="minDaysPresets"></div>
      </div>
    </div>

    <div class="result-bar"><span id="resultCount"></span></div>
    <div class="cards" id="cards"></div>
    <div class="load-more" id="loadMoreWrap"></div>
  </main>
  <button id="scrollTopBtn" class="scroll-top-btn" onclick="window.scrollTo({top:0,behavior:'smooth'})" title="맨 위로">↑</button>

  <div class="backdrop" id="backdrop" onclick="if(event.target===this) closeModal()">
    <div class="modal" id="modalBody"></div>
  </div>

  <script>
    const CATS = ["전체", "AI/IT", "창업", "정책/아이디어", "영상/콘텐츠", "디자인", "건축/공간", "문학/예술", "지원사업", "R&D"];
    const DAY_PRESETS = [{v:0,l:"전체"},{v:7,l:"7+"},{v:10,l:"10+"},{v:30,l:"30+"}];
    let ALL = [], FILTERED = [], SHOWN = 0;
    const PAGE = 60;
    let activeCat = "", activeAi = "", minDaysVal = 10;

    function setMinDays(v) {
      minDaysVal = Math.max(0, Math.min(60, Number(v) || 0));
      const sl = document.getElementById("minDaysSlider");
      if (sl && Number(sl.value) !== minDaysVal) sl.value = minDaysVal;
      const bg = document.getElementById("minDaysBadge");
      if (bg) bg.textContent = minDaysVal === 0 ? "전체" : `D-${minDaysVal}+`;
      const box = document.getElementById("minDaysPresets");
      if (box) {
        box.innerHTML = DAY_PRESETS.map(p =>
          `<button type="button" class="days-preset ${minDaysVal === p.v ? "active" : ""}" onclick="setMinDays(${p.v})">${p.l}</button>`
        ).join("");
      }
      if (ALL.length) renderList(false);
    }

    function esc(s) {
      return String(s || "").replace(/[&<>"']/g, m => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]));
    }
    function toggleTheme() {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("cr_static_theme", next);
    }
    document.documentElement.setAttribute("data-theme", localStorage.getItem("cr_static_theme") || "light");

    function ddayPill(it) {
      if (it.is_rolling) return `<span class="dday dday-open">상시모집</span>`;
      if (it.dday === null || it.dday === undefined) return `<span class="dday dday-closed">일정확인</span>`;
      if (it.dday < 0) return `<span class="dday dday-closed">마감</span>`;
      if (it.dday === 0) return `<span class="dday dday-urgent">오늘 마감</span>`;
      if (it.dday <= 7) return `<span class="dday dday-urgent">D-${it.dday}</span>`;
      return `<span class="dday dday-open">D-${it.dday}</span>`;
    }
    function aiPill(p) {
      if (p === "required") return `<span class="pill pill-req">AI 필수</span>`;
      if (p === "allowed") return `<span class="pill pill-allow">AI 허용</span>`;
      if (p === "prohibited") return `<span class="pill pill-prohib">AI 금지</span>`;
      return "";
    }
    function prizeHtml(it) {
      const tiers = (it.prize_breakdown || []).filter(p => p && (p.rank || p.amount));
      if (tiers.length) {
        return `<div class="prize-list">` + tiers.slice(0, 4).map(p =>
          `<span class="prize-chip">${p.rank ? `<span>${esc(p.rank)}</span>` : ""}<strong>${esc(p.amount || p.note)}</strong></span>`
        ).join("") + `</div>`;
      }
      return `<span class="spec-val spec-clamp">${esc(it.prize_summary || "상세 공고문 확인")}</span>`;
    }

    function renderChips(stats) {
      const ap = stats.ai_policy_counts || {};
      const req = ap.required || 0, allow = ap.allowed || 0, prohib = ap.prohibited || 0;
      const aiDefs = [
        { v: "", l: `AI 전체 ${ALL.length}`, t: "", c: "active" },
        { v: "usable", l: `사용가능 ${req + allow}`, t: "t-usable", c: "active-usable" },
        { v: "required", l: `필수 ${req}`, t: "t-req", c: "active-req" },
        { v: "allowed", l: `허용 ${allow}`, t: "t-allow", c: "active-allow" },
        { v: "prohibited", l: `금지 ${prohib}`, t: "t-prohib", c: "active-prohib" },
      ];
      document.getElementById("aiChips").innerHTML =
        aiDefs.map(d => `<button type="button" class="ai-seg-btn ${activeAi === d.v ? d.c : d.t}" onclick="activeAi='${d.v}';renderChips(window._STATS);renderList(false)">${d.l}</button>`).join("");
      document.getElementById("catChips").innerHTML = CATS.map(c => {
        const v = c === "전체" ? "" : c;
        return `<button type="button" class="cat-btn ${activeCat === v ? "active" : ""}" onclick="activeCat='${v}';renderChips(window._STATS);renderList(false)">${c}</button>`;
      }).join("");
    }

    function buildCardHtml(it, idx) {
      return `
        <article class="card" onclick="openModal(${idx})">
          <div class="card-head">
            <span class="source-label">${esc(it.primary_source_name)}</span>
            ${ddayPill(it)}
          </div>
          <h3 class="card-title">${esc(it.title)}</h3>
          <div class="card-org">${esc(it.organizer)}</div>
          ${it.card_description ? `<p class="card-desc">${esc(it.card_description)}</p>` : ""}
          <div class="card-specs">
            <div class="spec-row"><span class="spec-key spec-key-make">제작</span><div class="spec-val spec-clamp">${esc(it.deliverable_detail || "공고 요강 확인")}</div></div>
            <div class="spec-row"><span class="spec-key spec-key-prize">상금</span><div class="spec-val">${prizeHtml(it)}</div></div>
            <div class="spec-row"><span class="spec-key spec-key-elig">자격</span><div class="spec-val spec-clamp">${esc(it.eligibility_detail || "제한없음")}</div></div>
          </div>
          <div class="card-pills">
            ${it.is_new_today ? `<span class="pill pill-new">오늘 신규</span>` : ""}
            ${aiPill(it.ai_policy)}
            ${(it.categories || []).slice(0, 2).map(c => `<span class="pill pill-cat">${esc(c)}</span>`).join("")}
          </div>
          <div class="card-foot">
            <span>${esc(it.deadline_date || (it.is_rolling ? "상시모집" : "일정 확인"))}</span>
            <span class="go">상세 보기 →</span>
          </div>
        </article>`;
    }

    let _appending = false;
    function renderList(append) {
      const q = document.getElementById("qInput").value.trim().toLowerCase();
      const src = document.getElementById("sourceSel").value;
      const sort = document.getElementById("sortSel").value;
      const openOnly = document.getElementById("openOnly").checked;

      if (append && (_appending || SHOWN >= FILTERED.length)) return;
      _appending = true;
      try {
        if (!append) {
          FILTERED = ALL.filter(it => {
            if (openOnly && !(it.is_rolling || it.dday === null || it.dday >= 0)) return false;
            if (minDaysVal > 0 && !(it.is_rolling || (it.dday !== null && it.dday !== undefined && it.dday >= minDaysVal))) return false;
            if (src && it.primary_source_id !== src) return false;
            if (activeCat && !(it.categories || []).includes(activeCat)) return false;
            if (activeAi === "usable" && !["required", "allowed"].includes(it.ai_policy)) return false;
            else if (activeAi && activeAi !== "usable" && it.ai_policy !== activeAi) return false;
            if (q) {
              const hay = `${it.title} ${it.organizer} ${it.card_description} ${it.deliverable_detail} ${it.eligibility_detail} ${it.prize_summary} ${(it.tags || []).join(" ")}`.toLowerCase();
              if (!hay.includes(q)) return false;
            }
            return true;
          });

          FILTERED.sort((a, b) => {
            if (sort === "new" && a.is_new_today !== b.is_new_today) return a.is_new_today ? -1 : 1;
            if (sort === "prize") return (b.prize_total_krw || -1) - (a.prize_total_krw || -1);
            if (sort === "deadline_desc") {
              const ka = a.dday === null || a.dday === undefined ? [1, 0] : a.dday < 0 ? [2, -a.dday] : [0, -a.dday];
              const kb = b.dday === null || b.dday === undefined ? [1, 0] : b.dday < 0 ? [2, -b.dday] : [0, -b.dday];
              return ka[0] !== kb[0] ? ka[0] - kb[0] : ka[1] - kb[1];
            }
            const ka = a.dday === null || a.dday === undefined ? [1, 9999] : a.dday < 0 ? [2, -a.dday] : [0, a.dday];
            const kb = b.dday === null || b.dday === undefined ? [1, 9999] : b.dday < 0 ? [2, -b.dday] : [0, b.dday];
            return ka[0] !== kb[0] ? ka[0] - kb[0] : ka[1] - kb[1];
          });
          SHOWN = 0;
        }

        const start = SHOWN;
        const chunk = FILTERED.slice(start, start + PAGE);
        SHOWN = start + chunk.length;
        const cardsEl = document.getElementById("cards");
        if (!append) {
          cardsEl.innerHTML = chunk.length
            ? chunk.map((it, i) => buildCardHtml(it, start + i)).join("")
            : `<div style="grid-column:1/-1;text-align:center;padding:48px 16px;color:var(--ink-muted);">조건에 맞는 공모전이 없습니다.</div>`;
        } else if (chunk.length) {
          cardsEl.insertAdjacentHTML("beforeend", chunk.map((it, i) => buildCardHtml(it, start + i)).join(""));
        }

        document.getElementById("resultCount").textContent = `총 ${FILTERED.length.toLocaleString()}건 중 ${SHOWN.toLocaleString()}건 표시`;
        const wrap = document.getElementById("loadMoreWrap");
        if (SHOWN < FILTERED.length) {
          wrap.textContent = `아래로 스크롤하면 자동으로 이어서 불러옵니다 (남은 ${(FILTERED.length - SHOWN).toLocaleString()}건)`;
        } else if (FILTERED.length > 0) {
          wrap.textContent = `모든 공고를 불러왔습니다 (총 ${FILTERED.length.toLocaleString()}건)`;
        } else {
          wrap.textContent = "";
        }
      } finally {
        _appending = false;
      }
    }

    function checkInfiniteScroll() {
      const topBtn = document.getElementById("scrollTopBtn");
      if (topBtn) topBtn.classList.toggle("show", window.scrollY > 600);
      if (SHOWN < FILTERED.length && window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 900) {
        renderList(true);
      }
    }
    window.addEventListener("scroll", checkInfiniteScroll, { passive: true });
    if ("IntersectionObserver" in window) {
      const io = new IntersectionObserver(entries => {
        if (entries.some(e => e.isIntersecting) && SHOWN < FILTERED.length) {
          renderList(true);
        }
      }, { rootMargin: "900px 0px" });
      io.observe(document.getElementById("loadMoreWrap"));
    }

    function openModal(idx) {
      const it = FILTERED[idx];
      if (!it) return;
      const dd = it.deep_detail || {};
      const prizes = dd.prizes || it.prize_breakdown || [];
      const sched = dd.schedule || [];
      const evals = dd.evaluation_criteria || [];
      document.getElementById("modalBody").innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <span class="pill pill-cat">${esc(it.primary_source_name)}</span>
            ${ddayPill(it)} ${aiPill(it.ai_policy)}
          </div>
          <button class="icon-btn" onclick="closeModal()">닫기</button>
        </div>
        <h2>${esc(it.title)}</h2>
        ${it.ai_policy_note ? `<div class="box"><strong>AI 활용 규정:</strong> ${esc(it.ai_policy_note)}</div>` : ""}
        <div class="meta-grid">
          <div><div class="k">주최 / 주관</div><div class="v">${esc(it.organizer)}</div></div>
          <div><div class="k">마감 일정</div><div class="v">${esc(it.deadline_date || (it.is_rolling ? "상시 모집" : "공고문 확인"))}</div></div>
          <div><div class="k">참가 자격</div><div class="v">${esc(it.eligibility_detail || "제한없음")}</div></div>
          <div><div class="k">제작 · 제출물</div><div class="v">${esc(it.deliverable_detail || "공고문 참조")}</div></div>
        </div>
        ${(it.summary_3lines || []).length ? `<div class="box"><h4>핵심 요약</h4><ul>${it.summary_3lines.map(l => `<li>${esc(l)}</li>`).join("")}</ul></div>` : ""}
        ${dd.overview ? `<div class="box"><h4>상세 개요</h4><p>${esc(dd.overview)}</p></div>` : ""}
        ${prizes.length ? `<div class="box"><h4>상금 · 지원 내역</h4><table class="mini-tbl">${prizes.map(p => `<tr><td>${esc(p.rank)}</td><td><strong>${esc(p.amount)}</strong> ${p.note ? `(${esc(p.note)})` : ""}</td></tr>`).join("")}</table></div>` : ""}
        ${sched.length ? `<div class="box"><h4>추진 일정</h4><table class="mini-tbl">${sched.map(s => `<tr><td>${esc(s.stage)}</td><td>${esc(s.date)}</td></tr>`).join("")}</table></div>` : ""}
        ${evals.length ? `<div class="box"><h4>심사 기준</h4><table class="mini-tbl">${evals.map(e => `<tr><td>${esc(e.criterion)}</td><td>${esc(e.weight)}</td></tr>`).join("")}</table></div>` : ""}
        ${dd.how_to_apply ? `<div class="box"><h4>접수 방법</h4><p>${esc(dd.how_to_apply)}</p></div>` : ""}
        ${dd.contact ? `<div class="box"><h4>문의처</h4><p>${esc(dd.contact)}</p></div>` : ""}
        <div class="modal-foot">
          <button class="btn" onclick="closeModal()">닫기</button>
          <a class="btn btn-primary" href="${esc(it.apply_url)}" target="_blank" rel="noopener">공식 공고 보기</a>
        </div>`;
      document.getElementById("backdrop").classList.add("open");
    }
    function closeModal() { document.getElementById("backdrop").classList.remove("open"); }
    document.addEventListener("keydown", e => { if (e.key === "Escape") closeModal(); });

    function toggleSourceDrawer() {
      const dr = document.getElementById("sourceDrawer");
      const btn = document.getElementById("sourceExpandBtn");
      const open = dr.classList.toggle("open");
      btn.textContent = open ? "접기 ▴" : "전체 목록 ▾";
    }

    function renderSourceDirectory(dirGroups) {
      const groups = Array.isArray(dirGroups) ? dirGroups : [];
      const flat = groups.flatMap(g => g.items || []);
      const titleEl = document.getElementById("sourceBarTitle");
      if (titleEl) titleEl.innerHTML = `<span class="source-live-dot"></span>LIVE ${flat.length}곳`;

      const sorted = [...flat].sort((a, b) => (b.count || 0) - (a.count || 0));
      const strip = document.getElementById("sourceStrip");
      if (strip) {
        strip.innerHTML = sorted.map(s => {
          const shortName = String(s.name || "").replace(/\\s*\\([^)]*\\)/g, "").trim() || s.name;
          return `<a class="src-link-pill" href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.name)} 공식 페이지 열기">${esc(shortName)}${s.count ? `<span class="cnt">${s.count}</span>` : ""}<span class="arr">↗</span></a>`;
        }).join("");
        strip.addEventListener("wheel", e => {
          if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
            strip.scrollLeft += e.deltaY;
            e.preventDefault();
          }
        }, { passive: false });
      }

      const grid = document.getElementById("sourceDrawerGrid");
      if (grid) {
        grid.innerHTML = groups.map(g => `
          <div class="src-group-box">
            <div class="src-group-head">${esc(g.group)}<span>${(g.items || []).length}곳</span></div>
            <div class="src-group-list">
              ${(g.items || []).map(s => `
                <a class="src-dir-item" href="${esc(s.url)}" target="_blank" rel="noopener">
                  <span>${esc(s.name)}</span>
                  <span class="src-dir-meta">${s.count ? `${s.count}건` : "연동"} ↗</span>
                </a>`).join("")}
            </div>
          </div>`).join("");
      }
    }

    function renderTodayBanner(st) {
      const el = document.getElementById("todayBanner");
      if (!el) return;
      const now = new Date();
      const yyyy = now.getFullYear();
      const mm = String(now.getMonth() + 1).padStart(2, "0");
      const dd = String(now.getDate()).padStart(2, "0");
      const todayIso = `${yyyy}-${mm}-${dd}`;
      const weekdays = ["일", "월", "화", "수", "목", "금", "토"];

      const lastAt = (st.last_collected_at || "").trim();
      const lastDate = (st.last_collected_date || lastAt.slice(0, 10) || "").trim();
      const collectedToday = Boolean(lastDate && lastDate === todayIso);
      const lastTime = lastAt ? lastAt.replace("T", " ").slice(11, 16) : "";
      const lastNice = lastAt ? lastAt.replace("T", " ").slice(0, 16) : "기록 없음";

      let diffNote = "";
      if (lastDate && !collectedToday) {
        const d1 = new Date(todayIso + "T00:00:00");
        const d2 = new Date(lastDate + "T00:00:00");
        const daysAgo = Math.round((d1 - d2) / 86400000);
        if (daysAgo > 0) diffNote = `${daysAgo}일 전`;
      }

      const newCnt = st.today_new_count || 0;
      el.className = `today-card ${collectedToday ? "is-done" : "is-pending"}`;
      el.innerHTML = `
        <div class="today-cal">
          <span class="today-cal-ym">${yyyy}.${mm}</span>
          <span class="today-cal-day">${dd}</span>
          <span class="today-cal-wd">${weekdays[now.getDay()]}요일</span>
        </div>
        <div class="today-info">
          <span class="today-eyebrow">오늘 기준 자동 수집 현황</span>
          <div class="today-headline">
            <span class="today-pulse-dot"></span>
            ${collectedToday ? "오늘 수집 완료" : "오늘 아직 미수집"}
          </div>
          <div class="today-subrow">
            ${collectedToday
              ? `<span>${esc(lastTime || lastNice)} 업데이트</span><span class="today-new-chip">+${newCnt} 신규</span>`
              : `<span>마지막 ${esc(lastNice)}</span>${diffNote ? `<span class="today-pending-chip">${esc(diffNote)}</span>` : ""}`
            }
          </div>
        </div>
      `;
    }

    fetch("./data.json?t=" + Date.now()).then(r => r.json()).then(data => {
      // Recalculate D-day dynamically against visitor's real today date
      const now = new Date();
      const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      ALL = (data.items || []).map(it => {
        if (!it.is_rolling && it.deadline_date) {
          const m = String(it.deadline_date).slice(0, 10).split("-");
          if (m.length === 3) {
            const dl = new Date(Number(m[0]), Number(m[1]) - 1, Number(m[2]));
            it.dday = Math.round((dl - todayStart) / 86400000);
          }
        }
        return it;
      });
      window._STATS = data.stats || {};
      document.getElementById("updatedAt").textContent = "업데이트: " + (data.generated_at || "").replace("T", " ").slice(0, 16);
      const st = data.stats || {};
      const openLive = ALL.filter(it => it.is_rolling || it.dday === null || it.dday >= 0).length;
      renderSourceDirectory(st.sources_directory || []);
      renderTodayBanner(st);
      document.getElementById("heroStats").innerHTML = `
        <span>전체 공고<strong>${(st.total_contests || ALL.length).toLocaleString()}</strong></span>
        <span>진행 중<strong>${openLive.toLocaleString()}</strong></span>
        <span>오늘 신규<strong>${(st.today_new_count || 0).toLocaleString()}</strong></span>
        <span>연동 출처<strong>${(st.by_source || []).length}곳</strong></span>`;
      const sel = document.getElementById("sourceSel");
      sel.innerHTML = `<option value="">전체 출처</option>` +
        (st.by_source || []).map(s => `<option value="${esc(s.source_id)}">${esc(s.source_name)} (${s.count})</option>`).join("");
      renderChips(st);
      setMinDays(10);
    });
  </script>
</body>
</html>
"""


def export_static_site(today_new_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Export all active contests to `docs/index.html` + `docs/data.json` for GitHub Pages."""
    init_db()
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    today_prefix = date.today().isoformat()

    with get_conn() as conn:
        if today_new_ids is None:
            new_set = {
                r[0]
                for r in conn.execute(
                    "SELECT id FROM contests WHERE is_active=1 AND created_at LIKE ?",
                    (f"{today_prefix}%",),
                ).fetchall()
            }
        else:
            new_set = set(today_new_ids)
        rows = conn.execute("SELECT * FROM contests WHERE is_active=1 ORDER BY updated_at DESC").fetchall()
        by_source = [
            dict(r)
            for r in conn.execute(
                "SELECT primary_source_id AS source_id, primary_source_name AS source_name, COUNT(*) AS count "
                "FROM contests WHERE is_active=1 GROUP BY primary_source_id ORDER BY count DESC"
            ).fetchall()
        ]
        ai_counts = dict(
            conn.execute(
                "SELECT COALESCE(ai_policy, 'unspecified'), COUNT(*) FROM contests WHERE is_active=1 GROUP BY ai_policy"
            ).fetchall()
        )
        last_crawl_row = conn.execute(
            "SELECT MAX(finished_at) AS last_at FROM crawl_runs WHERE status='ok' AND finished_at IS NOT NULL"
        ).fetchone()
        last_collected_at = (last_crawl_row["last_at"] or "") if last_crawl_row else ""

    state_path = BASE_DIR / "state.json"
    if state_path.exists():
        try:
            st_json = json.loads(state_path.read_text(encoding="utf-8"))
            st_run_at = (st_json.get("last_run_at") or "").strip()
            if st_run_at and st_run_at > last_collected_at:
                last_collected_at = st_run_at
        except Exception:
            pass
    last_collected_date = last_collected_at[:10] if len(last_collected_at) >= 10 else ""

    count_map = {s["source_id"]: s["count"] for s in by_source}
    cfg_map = {s["id"]: s for s in load_sources_config()}
    sources_directory = []
    seen_sids = set()
    for gname, sids in SOURCE_GROUPS:
        gitems = []
        for sid in sids:
            if sid in cfg_map:
                seen_sids.add(sid)
                sc = cfg_map[sid]
                gitems.append({
                    "id": sid,
                    "name": sc.get("name", sid),
                    "url": sc.get("url", ""),
                    "count": int(count_map.get(sid, 0)),
                })
        if gitems:
            gitems.sort(key=lambda x: x["count"], reverse=True)
            sources_directory.append({"group": gname, "items": gitems})
    leftover = [
        {"id": sid, "name": sc.get("name", sid), "url": sc.get("url", ""), "count": int(count_map.get(sid, 0))}
        for sid, sc in cfg_map.items() if sid not in seen_sids
    ]
    if leftover:
        sources_directory.append({"group": "기타 출처", "items": leftover})

    items = [_row_to_static_item(r, new_set) for r in rows]
    open_cnt = sum(1 for it in items if it["is_rolling"] or it["dday"] is None or it["dday"] >= 0)

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "stats": {
            "total_contests": len(items),
            "open_contests": open_cnt,
            "today_new_count": len(new_set),
            "last_collected_at": last_collected_at,
            "last_collected_date": last_collected_date,
            "ai_policy_counts": ai_counts,
            "by_source": by_source,
            "sources_directory": sources_directory,
        },
        "items": items,
    }

    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")
    (DOCS_DIR / "index.html").write_text(_build_static_html(), encoding="utf-8")
    data_path = DOCS_DIR / "data.json"
    data_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    return {
        "docs_dir": str(DOCS_DIR),
        "total_items": len(items),
        "open_items": open_cnt,
        "today_new_count": len(new_set),
        "data_json_kb": round(data_path.stat().st_size / 1024, 1),
    }


def git_publish_docs(commit_msg: Optional[str] = None) -> Dict[str, Any]:
    """
    Commit and push `docs/` to GitHub Pages if this folder is a git repo with an `origin` remote.
    Safely skips (without failing the daily run) if GitHub is not connected yet.
    """
    if not AUTO_GIT_PUSH:
        return {"pushed": False, "skipped_reason": "AUTO_GIT_PUSH=false"}

    if not (BASE_DIR / ".git").exists():
        return {"pushed": False, "skipped_reason": "Git 저장소가 아직 초기화되지 않음 (.git 없음)"}

    def _run_git(args: List[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    rem = _run_git(["remote", "get-url", "origin"])
    if rem.returncode != 0 or not rem.stdout.strip():
        return {"pushed": False, "skipped_reason": "GitHub origin 원격 저장소가 연결되지 않음"}

    _run_git(["add", "docs/"])
    diff = _run_git(["diff", "--cached", "--quiet"])
    if diff.returncode == 0:
        return {"pushed": False, "skipped_reason": "docs/ 변경 사항 없음"}

    msg = commit_msg or f"chore: daily contest radar update ({date.today().isoformat()})"
    cm = _run_git(["commit", "-m", msg])
    if cm.returncode != 0:
        return {"pushed": False, "error": f"git commit 실패: {cm.stderr.strip()[:200]}"}

    ps = _run_git(["push", "origin", "HEAD"])
    if ps.returncode != 0:
        return {"pushed": False, "error": f"git push 실패: {ps.stderr.strip()[:200]}"}

    return {"pushed": True, "remote": rem.stdout.strip(), "message": msg}


if __name__ == "__main__":
    res = export_static_site()
    print("STATIC_EXPORT:", json.dumps(res, ensure_ascii=False, indent=2))
