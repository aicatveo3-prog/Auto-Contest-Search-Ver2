from __future__ import annotations

import argparse
import io
import json
import os
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from backend.database import get_conn, init_db, utcnow_iso
from backend.worker.llm_client import OpenCodeDeepSeekClient

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}
_ROBOTS_CACHE: Dict[str, Optional[RobotFileParser]] = {}
OPENCODE_LOG_PATH = Path.home() / ".local" / "share" / "opencode" / "log" / "opencode.log"

BULK_DEEP_SYSTEM_PROMPT = """공모전·지원사업 공고/첨부문서를 분석해 입력된 모든 contest_id를 빠짐없이 JSON 배열로 반환하세요(설명·마크다운 금지).
규칙:
- 영문 공고도 자연스러운 한국어 작성, 달러($)는 원화(1$=1,400원) 병기.
- 원문에 있는 사실만 기재, 없으면 [] 또는 "".
- card_description: '제작' 위에 표시될 친절한 공모전 소개 1~2문장(70~130자).
- deliverable_detail: 무엇을 만들어 제출하는지 1줄(최대 75자).
- eligibility_detail: 연령·신분·지역·개인/팀 등 참가자격 1줄(최대 75자).
- prizes: 1등(대상)·2등(최우수)·3등(우수) 등 등수별 분리 기재.
- ai_policy: required|allowed|prohibited|unspecified, ai_policy_note: 근거 1문장.
스키마:
[{"contest_id":1,"card_description":"","deliverable_detail":"","eligibility_detail":"","overview":"2~3문장","key_highlights":["1줄","2줄","3줄"],"eligibility":[""],"exclusions":[],"schedule":[{"stage":"","date":""}],"prizes":[{"rank":"","amount":"","note":""}],"prize_summary":"","evaluation_criteria":[{"criterion":"","weight":""}],"required_documents":[""],"how_to_apply":"","contact":"","tips_and_warnings":[],"ai_policy":"unspecified","ai_policy_note":""}]"""


def _can_fetch(url: str) -> bool:
    p = urlparse(url)
    origin = f"{p.scheme}://{p.netloc}"
    if origin not in _ROBOTS_CACHE:
        rp = RobotFileParser()
        try:
            r = requests.get(origin + "/robots.txt", headers=HEADERS, timeout=4)
            if r.status_code == 200 and "<html" not in r.text[:200].lower():
                rp.parse(r.text.splitlines())
                _ROBOTS_CACHE[origin] = rp
            else:
                _ROBOTS_CACHE[origin] = None
        except Exception:
            _ROBOTS_CACHE[origin] = None
    rp = _ROBOTS_CACHE[origin]
    if rp is None:
        return True
    try:
        return rp.can_fetch("*", url)
    except Exception:
        return True


def _parse_doc_bytes(fname: str, data: bytes) -> str:
    ext = Path(fname).suffix.lower()
    if not ext:
        if data[:4] == b"%PDF":
            ext = ".pdf"
        elif data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            ext = ".hwp"
        elif data[:2] == b"PK":
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    ns = zf.namelist()
                    if any("Contents/section" in n for n in ns):
                        ext = ".hwpx"
                    elif any("word/document.xml" in n for n in ns):
                        ext = ".docx"
            except Exception:
                pass
    try:
        if ext == ".pdf":
            import pymupdf
            doc = pymupdf.open(stream=data, filetype="pdf")
            txt = "\n".join(page.get_text("text").strip() for page in doc[:10])
            doc.close()
            return txt[:4500]
        if ext == ".hwpx":
            lines = []
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for sec in sorted(n for n in zf.namelist() if re.match(r"Contents/section\d+\.xml$", n, re.I)):
                    root = ET.fromstring(zf.read(sec))
                    for el in root.iter():
                        if el.tag.split("}")[-1] == "p":
                            line = "".join(s.text for s in el.iter() if s.tag.split("}")[-1] == "t" and s.text).strip()
                            if line:
                                lines.append(line)
            return "\n".join(lines)[:4500]
        if ext == ".hwp":
            import olefile
            ole = olefile.OleFileIO(io.BytesIO(data))
            try:
                if ole.exists("PrvText"):
                    return ole.openstream("PrvText").read().decode("utf-16le", errors="ignore").strip()[:4500]
            finally:
                ole.close()
        if ext == ".docx":
            import docx
            d = docx.Document(io.BytesIO(data))
            return "\n".join(p.text.strip() for p in d.paragraphs if p.text.strip())[:4500]
    except Exception:
        pass
    return ""


def _fetch_context(row: Dict[str, Any]) -> Dict[str, Any]:
    url = row["apply_url"]
    raw_body = row.get("raw_body") or ""
    sources: List[str] = []
    atts_meta: List[Dict[str, Any]] = []
    page_text = ""
    doc_text = ""

    if url and url.startswith("http"):
        try:
            r = requests.get(url, headers=HEADERS, timeout=8)
            if r.status_code == 200 and len(r.text) > 250:
                sp = BeautifulSoup(r.text, "html.parser")
                seen_urls = set()
                for a in sp.find_all("a", href=True):
                    href = (a.get("href") or "").strip()
                    txt = a.get_text(" ", strip=True)
                    combo = (href + " " + txt).lower()
                    if any(k in combo for k in [".pdf", ".hwpx", ".hwp", ".docx", "filedown", "downloadfile"]):
                        if href and not href.startswith(("#", "javascript")):
                            dl = urljoin(url, href)
                            if dl in seen_urls:
                                continue
                            seen_urls.add(dl)
                            allowed = _can_fetch(dl)
                            name = txt[:90] or Path(urlparse(dl).path).name or "첨부파일"
                            atts_meta.append({"name": unquote(name), "url": dl, "allowed_by_robots": allowed})

                for tag in sp(["script", "style", "noscript", "header", "footer", "nav", "svg"]):
                    tag.decompose()
                page_text = re.sub(r"\n{3,}", "\n\n", sp.get_text("\n", strip=True))[:2200]
                if len(page_text) > 80:
                    sources.append("웹 상세 페이지 본문")

                atts_meta.sort(
                    key=lambda x: (
                        any(k in x["name"] for k in ["공고", "요강", "안내", "개요", "모집"]),
                        x["name"].lower().endswith((".pdf", ".hwpx", ".hwp", ".docx")),
                    ),
                    reverse=True,
                )
                for att in atts_meta[:2]:
                    if not att.get("allowed_by_robots"):
                        continue
                    try:
                        rd = requests.get(att["url"], headers={**HEADERS, "Referer": url}, timeout=10)
                        ct = (rd.headers.get("Content-Type") or "").lower()
                        if rd.status_code == 200 and len(rd.content) <= 8 * 1024 * 1024 and "text/html" not in ct:
                            parsed = _parse_doc_bytes(att["name"], rd.content)
                            if len(parsed) > 80:
                                doc_text = parsed[:2400]
                                att["parsed"] = True
                                sources.append(f"첨부파일: {att['name']}")
                                break
                    except Exception:
                        continue
        except Exception:
            pass

    if not page_text and raw_body:
        page_text = raw_body[:1800]
        sources.append("수집 본문")
    if not sources:
        sources.append("공고 메타데이터")

    if doc_text:
        combined = f"{page_text[:550]}\n[첨부문서]\n{doc_text[:900]}"
    else:
        combined = page_text[:1100]

    return {
        "contest_id": row["id"],
        "source": row["primary_source_name"],
        "title": row["title"],
        "organizer": row["organizer"],
        "deadline": row.get("deadline_date") or ("상시" if row.get("is_rolling") else ""),
        "prize_hint": row.get("prize_summary") or "",
        "text": combined,
        "analyzed_sources": sources,
        "attachments_meta": atts_meta[:5],
    }


def _check_opencode_rate_limit(since_ts: float) -> Optional[str]:
    """Detect if OpenCode Go rolling quota limit was recently logged."""
    try:
        if not OPENCODE_LOG_PATH.exists():
            return None
        if OPENCODE_LOG_PATH.stat().st_mtime < since_ts - 5:
            return None
        tail = OPENCODE_LOG_PATH.read_text(encoding="utf-8", errors="ignore")[-4000:]
        for line in reversed(tail.splitlines()):
            if "usage limit reached" in line.lower() or "rate limit" in line.lower() or "too many requests" in line.lower():
                return line.strip()[-220:]
    except Exception:
        pass
    return None


def _save_batch_results(batch_ctxs: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> int:
    ctx_map = {c["contest_id"]: c for c in batch_ctxs}
    now = utcnow_iso()
    saved = 0
    with get_conn() as conn:
        for obj in results:
            if not isinstance(obj, dict):
                continue
            cid = obj.get("contest_id")
            if cid not in ctx_map:
                continue
            ctx = ctx_map[cid]

            deep_obj = dict(obj)
            deep_obj.pop("contest_id", None)
            deep_obj["analyzed_sources"] = ctx["analyzed_sources"]
            deep_obj["analyzed_model"] = "DeepSeek V4.1"

            highlights = deep_obj.get("key_highlights") if isinstance(deep_obj.get("key_highlights"), list) else []
            hl_json = json.dumps([str(x).strip() for x in highlights[:3] if str(x).strip()], ensure_ascii=False)

            prizes = deep_obj.get("prizes") if isinstance(deep_obj.get("prizes"), list) else []
            clean_pb = []
            for p in prizes[:6]:
                if isinstance(p, dict) and (p.get("rank") or p.get("amount")):
                    clean_pb.append({
                        "rank": str(p.get("rank") or "").strip()[:32],
                        "amount": str(p.get("amount") or "").strip()[:48],
                        "note": str(p.get("note") or "").strip()[:32],
                    })
            pb_json = json.dumps(clean_pb, ensure_ascii=False)

            cdesc = str(deep_obj.get("card_description") or "").strip()[:360]
            if not cdesc and deep_obj.get("overview"):
                cdesc = str(deep_obj["overview"]).strip()[:240]
            deliv = str(deep_obj.get("deliverable_detail") or "").strip()[:240]
            elig = str(deep_obj.get("eligibility_detail") or "").strip()[:240]
            if not elig and isinstance(deep_obj.get("eligibility"), list) and deep_obj["eligibility"]:
                elig = " · ".join(str(x).strip() for x in deep_obj["eligibility"][:2] if str(x).strip())[:180]
            psum = str(deep_obj.get("prize_summary") or "").strip()[:180]

            ai_pol = str(deep_obj.get("ai_policy") or "unspecified").strip().lower()
            if ai_pol not in ("required", "allowed", "prohibited", "unspecified"):
                ai_pol = "unspecified"
            ai_note = str(deep_obj.get("ai_policy_note") or "").strip()[:300]

            conn.execute(
                """
                UPDATE contests
                SET deep_detail_json = ?,
                    deep_analyzed_at = ?,
                    attachments_json = ?,
                    summary_3lines_json = CASE WHEN ? != '[]' THEN ? ELSE summary_3lines_json END,
                    prize_breakdown_json = CASE WHEN ? != '[]' THEN ? ELSE prize_breakdown_json END,
                    prize_summary = CASE WHEN ? != '' THEN ? ELSE prize_summary END,
                    card_description = CASE WHEN ? != '' THEN ? ELSE card_description END,
                    deliverable_detail = CASE WHEN ? != '' THEN ? ELSE deliverable_detail END,
                    eligibility_detail = CASE WHEN ? != '' THEN ? ELSE eligibility_detail END,
                    ai_policy = ?,
                    ai_policy_note = CASE WHEN ? != '' THEN ? ELSE ai_policy_note END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    json.dumps(deep_obj, ensure_ascii=False),
                    now,
                    json.dumps(ctx["attachments_meta"], ensure_ascii=False),
                    hl_json, hl_json,
                    pb_json, pb_json,
                    psum, psum,
                    cdesc, cdesc,
                    deliv, deliv,
                    elig, elig,
                    ai_pol,
                    ai_note, ai_note,
                    now,
                    int(cid),
                ),
            )
            saved += 1
    return saved


def select_remaining_contests(limit: int = 2000, include_closed: bool = True) -> List[Dict[str, Any]]:
    today = date.today().isoformat()
    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT c.id, c.title, c.organizer, c.apply_url, c.deadline_date, c.is_rolling,
                       c.prize_summary, c.primary_source_name,
                       (SELECT r.raw_body FROM raw_items r WHERE r.detail_url = c.apply_url ORDER BY r.id DESC LIMIT 1) AS raw_body
                FROM contests c
                WHERE c.is_active = 1
                  AND (c.deep_detail_json IS NULL OR c.deep_detail_json = '')
                """
            ).fetchall()
        ]

    if not include_closed:
        rows = [r for r in rows if r["is_rolling"] or not r["deadline_date"] or r["deadline_date"] >= today]

    def _sort_key(r: Dict[str, Any]):
        dl = r.get("deadline_date") or ""
        if dl and dl >= today:
            return (0, dl, -r["id"])
        if r.get("is_rolling") or not dl:
            return (1, "9999-99-99", -r["id"])
        return (2, dl, -r["id"])

    rows.sort(key=_sort_key)
    return rows[:limit]


def run_bulk_deepseek_analysis(
    limit: int = 2000,
    batch_size: int = 5,
    workers: int = 4,
    chunk_size: int = 40,
    include_closed: bool = True,
    wait_on_ratelimit_min: int = 0,
) -> Dict[str, Any]:
    init_db()
    targets = select_remaining_contests(limit=limit, include_closed=include_closed)
    total_targets = len(targets)
    if not targets:
        return {"selected": 0, "updated": 0, "attachments_parsed": 0, "failed_batches": 0, "rate_limited": False}

    print(
        f"[BulkDeepSeek] Starting DeepSeek V4.1 document analysis for {total_targets} contests "
        f"(batch={batch_size}, workers={workers}, chunk={chunk_size}, include_closed={include_closed})",
        flush=True,
    )

    total_saved = 0
    total_att_parsed = 0
    failed_batches = 0
    rate_limit_msg: Optional[str] = None
    consecutive_failures = 0

    for c_start in range(0, total_targets, chunk_size):
        chunk_rows = targets[c_start : c_start + chunk_size]
        chunk_num = (c_start // chunk_size) + 1
        total_chunks = (total_targets + chunk_size - 1) // chunk_size

        # 1) Fetch live detail pages + robots-allowed attachments for this chunk in parallel
        ctxs: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=15) as pool:
            futs = [pool.submit(_fetch_context, r) for r in chunk_rows]
            for fut in as_completed(futs):
                try:
                    ctxs.append(fut.result())
                except Exception:
                    pass
        # Preserve original priority order
        order_idx = {r["id"]: i for i, r in enumerate(chunk_rows)}
        ctxs.sort(key=lambda x: order_idx.get(x["contest_id"], 999999))
        chunk_att = sum(1 for c in ctxs if any("첨부파일:" in s for s in c["analyzed_sources"]))
        total_att_parsed += chunk_att
        print(
            f"[BulkDeepSeek] Chunk {chunk_num}/{total_chunks}: fetched {len(ctxs)} pages ({chunk_att} docs parsed). Analyzing with DeepSeek V4.1...",
            flush=True,
        )

        # 2) Run DeepSeek V4.1 in parallel batches of `batch_size`
        batches = [ctxs[i : i + batch_size] for i in range(0, len(ctxs), batch_size)]

        def _process_batch(b_ctxs: List[Dict[str, Any]]):
            t_start = time.time()
            payload = [
                {
                    "contest_id": c["contest_id"],
                    "source": c["source"],
                    "title": c["title"],
                    "organizer": c["organizer"],
                    "deadline": c["deadline"],
                    "prize_hint": c["prize_hint"],
                    "text": c["text"],
                }
                for c in b_ctxs
            ]
            client = OpenCodeDeepSeekClient()
            last_exc = None
            for attempt in range(2):
                try:
                    parsed, meta = client.complete_json(
                        system_prompt=BULK_DEEP_SYSTEM_PROMPT,
                        user_prompt=json.dumps(payload, ensure_ascii=False),
                        task_type="bulk_deep",
                        items_count=len(payload),
                        timeout_sec=150,
                    )
                    if isinstance(parsed, dict):
                        parsed = parsed.get("results") or parsed.get("items") or [parsed]
                    if not isinstance(parsed, list):
                        raise ValueError(f"Expected JSON array, got {type(parsed)}")
                    return parsed, meta, t_start
                except Exception as exc:
                    last_exc = exc
                    if "usage limit" in str(exc).lower() or "rate limit" in str(exc).lower():
                        raise
            raise last_exc

        stop_due_to_limit = False
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_process_batch, b): (idx, b) for idx, b in enumerate(batches)}
            for fut in as_completed(futs):
                b_idx, b_ctxs = futs[fut]
                try:
                    results, meta, _ = fut.result()
                    saved = _save_batch_results(b_ctxs, results)
                    total_saved += saved
                    consecutive_failures = 0
                    print(
                        f"  [Chunk {chunk_num}/{total_chunks} · B{b_idx + 1}/{len(batches)}] OK +{saved}/{len(b_ctxs)} "
                        f"({meta.get('latency_ms', 0)/1000:.1f}s | cumulative={total_saved}/{total_targets})",
                        flush=True,
                    )
                except Exception as exc:
                    failed_batches += 1
                    consecutive_failures += 1
                    err_s = str(exc)[:200]
                    rl = _check_opencode_rate_limit(time.time() - 60)
                    print(
                        f"  [Chunk {chunk_num}/{total_chunks} · B{b_idx + 1}/{len(batches)}] FAILED: {err_s}",
                        flush=True,
                    )
                    if rl or "usage limit" in err_s.lower() or "rate limit" in err_s.lower():
                        rate_limit_msg = rl or err_s
                        stop_due_to_limit = True
                    elif consecutive_failures >= 6:
                        rate_limit_msg = f"6 consecutive batch failures (last: {err_s})"
                        stop_due_to_limit = True

        if stop_due_to_limit:
            print(f"[BulkDeepSeek] STOPPING cleanly due to rate/error guard: {rate_limit_msg}", flush=True)
            break

    with get_conn() as conn:
        total_deep_db = conn.execute("SELECT COUNT(*) FROM contests WHERE is_active=1 AND deep_detail_json != ''").fetchone()[0]
        total_cards_db = conn.execute("SELECT COUNT(*) FROM contests WHERE is_active=1 AND card_description != ''").fetchone()[0]
        remaining_db = conn.execute("SELECT COUNT(*) FROM contests WHERE is_active=1 AND (deep_detail_json IS NULL OR deep_detail_json = '')").fetchone()[0]

    return {
        "selected": total_targets,
        "newly_analyzed": total_saved,
        "attachments_parsed": total_att_parsed,
        "failed_batches": failed_batches,
        "rate_limited": bool(rate_limit_msg),
        "rate_limit_msg": rate_limit_msg or "",
        "total_deep_in_db": total_deep_db,
        "total_cards_in_db": total_cards_db,
        "remaining_in_db": remaining_db,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--chunk-size", type=int, default=40)
    parser.add_argument("--open-only", action="store_true")
    args = parser.parse_args()
    res = run_bulk_deepseek_analysis(
        limit=args.limit,
        batch_size=args.batch_size,
        workers=args.workers,
        chunk_size=args.chunk_size,
        include_closed=not args.open_only,
    )
    print("FINAL_RESULT:", json.dumps(res, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
