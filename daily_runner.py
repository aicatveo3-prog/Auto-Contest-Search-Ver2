from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List

from backend.config import BASE_DIR, DATA_DIR, KAKAO_AI_POLICY_FILTER, SITE_PUBLIC_URL
from backend.database import get_conn, init_db
from backend.worker.bulk_deepseek_deep_analyzer import run_bulk_deepseek_analysis
from backend.worker.pipeline import run_collection_pipeline
from backend.worker.static_exporter import export_static_site, git_publish_docs
from kakao import send_daily_contest_notification

STATE_PATH = BASE_DIR / "state.json"
LOCK_PATH = DATA_DIR / "daily_run.lock"
LOG_DIR = DATA_DIR / "daily_logs"
STALE_LOCK_SECONDS = 7200  # 2 hours


def _log(msg: str, log_file: Path) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state() -> Dict[str, Any]:
    if not STATE_PATH.exists():
        return {}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: Dict[str, Any]) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def acquire_lock() -> bool:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_PATH.exists():
        age = time.time() - LOCK_PATH.stat().st_mtime
        if age < STALE_LOCK_SECONDS:
            return False
        try:
            LOCK_PATH.unlink()
        except Exception:
            return False
    try:
        fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "started_at": datetime.now().isoformat()}))
        return True
    except FileExistsError:
        return False


def release_lock() -> None:
    try:
        if LOCK_PATH.exists():
            LOCK_PATH.unlink()
    except Exception:
        pass


def wait_for_internet(max_wait_sec: int = 60, log_file: Path | None = None) -> bool:
    """Wait up to `max_wait_sec` seconds for network connectivity (useful on Windows logon)."""
    deadline = time.time() + max_wait_sec
    hosts = [("kapi.kakao.com", 443), ("1.1.1.1", 443), ("8.8.8.8", 53)]
    attempt = 0
    while True:
        attempt += 1
        for host, port in hosts:
            try:
                with socket.create_connection((host, port), timeout=3):
                    return True
            except OSError:
                continue
        if time.time() >= deadline:
            return False
        if attempt == 1 and log_file:
            _log(f"인터넷 연결 대기 중 (최대 {max_wait_sec}초)...", log_file)
        time.sleep(3)


def _get_active_contest_ids() -> set[int]:
    with get_conn() as conn:
        return {r[0] for r in conn.execute("SELECT id FROM contests WHERE is_active=1").fetchall()}


def _fetch_contests_by_ids(ids: List[int]) -> List[Dict[str, Any]]:
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT id, title, organizer, primary_source_name, categories_json, deadline_date, is_rolling,
                   prize_summary, prize_breakdown_json, eligibility_detail, deliverable_detail,
                   card_description, ai_policy, ai_policy_note, apply_url
            FROM contests
            WHERE id IN ({placeholders})
            ORDER BY
              CASE WHEN ai_policy IN ('required', 'allowed') THEN 0 ELSE 1 END,
              CASE WHEN deadline_date IS NOT NULL THEN 0 ELSE 1 END,
              deadline_date ASC,
              id DESC
            """,
            ids,
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["prize_breakdown"] = json.loads(d.get("prize_breakdown_json") or "[]")
        d["categories"] = json.loads(d.get("categories_json") or "[]")
        out.append(d)
    return out


def run_daily(
    force: bool = False,
    dry_run: bool = False,
    skip_collect: bool = False,
    skip_kakao: bool = False,
    skip_git: bool = False,
    max_items_per_source: int = 12,
) -> int:
    today_s = date.today().isoformat()
    log_file = LOG_DIR / f"{today_s}.log"

    # 1. Once-per-day guard via state.json
    state = load_state()
    if not force and not dry_run and state.get("last_success_date") == today_s:
        _log(f"오늘({today_s}) 이미 실행 완료됨(state.json 가드). 스킵합니다.", log_file)
        return 0

    # 2. Duplicate execution lock guard
    if not acquire_lock():
        _log("이미 다른 daily_runner.py 인스턴스가 실행 중입니다(lock 파일 존재). 종료합니다.", log_file)
        return 0

    try:
        _log("=" * 56, log_file)
        _log(f"공모전 레이더 일일 자동화 시작 (date={today_s}, force={force}, dry_run={dry_run})", log_file)

        # 3. Wait up to 60s for Internet (critical on Windows login wake-up)
        if not wait_for_internet(max_wait_sec=60, log_file=log_file):
            _log("[오류] 60초 동안 인터넷 연결이 확인되지 않아 실행을 중단합니다(다음 로그인 시 재시도).", log_file)
            return 1

        init_db()
        before_ids = _get_active_contest_ids()
        _log(f"수집 전 기존 공고 수: {len(before_ids):,}건", log_file)

        # 4. Collect & normalize new contests from all active platforms
        collect_summary: Dict[str, Any] = {}
        if not skip_collect:
            _log(f"25개 소스 신규 공고 수집 및 DeepSeek V4.1 1차 정제 시작 (소스당 최대 {max_items_per_source}건)...", log_file)
            collect_summary = run_collection_pipeline(
                max_items_per_source=max_items_per_source,
                fetch_details=False,
                process_with_llm=True,
                batch_size=5,
                llm_workers=4,
            )
            _log(
                f"수집 완료: raw_fetched={collect_summary.get('total_fetched', 0)}, "
                f"accepted={collect_summary.get('total_accepted', 0)}, rejected={collect_summary.get('total_rejected', 0)}",
                log_file,
            )
        else:
            _log("--skip-collect 옵션으로 크롤링을 건너뜁니다.", log_file)

        after_ids = _get_active_contest_ids()
        new_ids = sorted(after_ids - before_ids)
        _log(f"중복 제거 후 오늘 신규 판별 공고: {len(new_ids)}건 (누적 {len(after_ids):,}건)", log_file)

        # 5. DeepSeek V4.1 full document + card spec analysis on newly added unanalyzed contests
        deep_summary: Dict[str, Any] = {}
        if not skip_collect:
            _log("미분석 신규 공고 DeepSeek V4.1 심층 문서 분석 + 카드 스펙 생성 실행...", log_file)
            deep_summary = run_bulk_deepseek_analysis(
                limit=max(len(new_ids) + 10, 40),
                batch_size=3,
                workers=4,
                chunk_size=30,
                include_closed=False,
            )
            _log(
                f"심층 분석 완료: newly_analyzed={deep_summary.get('newly_analyzed', 0)}, "
                f"attachments_parsed={deep_summary.get('attachments_parsed', 0)}",
                log_file,
            )

        # 6. Export static site to docs/ + optional GitHub Pages auto-push
        export_info = export_static_site(today_new_ids=new_ids)
        _log(
            f"정적 페이지 생성 완료 (docs/): total={export_info['total_items']}건, "
            f"open={export_info['open_items']}건, data.json={export_info['data_json_kb']}KB",
            log_file,
        )

        git_info: Dict[str, Any] = {"pushed": False, "skipped_reason": "skip_git"}
        if not skip_git and not dry_run:
            git_info = git_publish_docs(f"chore: daily contest update {today_s} (+{len(new_ids)} new)")
            _log(f"GitHub Pages 배포 결과: {json.dumps(git_info, ensure_ascii=False)}", log_file)

        # 7. Send KakaoTalk 'Send to Me' notification (filtered by KAKAO_AI_POLICY_FILTER)
        all_new_items = _fetch_contests_by_ids(new_ids)
        policy_filter = (KAKAO_AI_POLICY_FILTER or "required").lower()
        if policy_filter == "required":
            notify_items = [it for it in all_new_items if (it.get("ai_policy") or "").lower() == "required"]
            filter_label = "AI필수"
        elif policy_filter == "usable":
            notify_items = [it for it in all_new_items if (it.get("ai_policy") or "").lower() in ("required", "allowed")]
            filter_label = "AI가능"
        else:
            notify_items = all_new_items
            filter_label = ""

        _log(
            f"카톡 알림 필터({policy_filter}): 전체 신규 {len(all_new_items)}건 중 발송 대상 {len(notify_items)}건",
            log_file,
        )
        kakao_info: Dict[str, Any] = {"ok": True, "skipped": True}
        if not skip_kakao:
            try:
                kakao_info = send_daily_contest_notification(
                    new_items=notify_items,
                    total_active=len(after_ids),
                    run_date=today_s,
                    url=SITE_PUBLIC_URL,
                    dry_run=dry_run,
                    filter_label=filter_label,
                    total_new_before_filter=len(all_new_items),
                )
                _log(
                    f"카카오톡 알림 완료 (dry_run={dry_run}, sent={kakao_info.get('sent_count', 0)}통)",
                    log_file,
                )
                if dry_run:
                    for idx, m in enumerate(kakao_info.get("messages", []), 1):
                        _log(f"--- [미리보기 #{idx} ({len(m)}자)] ---\n{m}", log_file)
            except Exception as exc:
                kakao_info = {"ok": False, "error": str(exc)}
                _log(f"[카카오톡 발송 실패] {exc}", log_file)
        else:
            _log("--skip-kakao 옵션으로 카카오톡 발송을 건너뜁니다.", log_file)

        # 8. Persist state.json on real run (only mark date complete if kakao didn't fail when enabled)
        if not dry_run:
            kakao_ok = skip_kakao or bool(kakao_info.get("ok"))
            new_state = {
                "last_run_at": datetime.now().isoformat(timespec="seconds"),
                "last_success_date": today_s if kakao_ok else state.get("last_success_date", ""),
                "last_new_count": len(new_ids),
                "total_active": len(after_ids),
                "kakao_ok": kakao_ok,
                "kakao_sent_count": kakao_info.get("sent_count", 0),
                "git_pushed": bool(git_info.get("pushed")),
            }
            save_state(new_state)
            _log(f"state.json 업데이트 완료: {json.dumps(new_state, ensure_ascii=False)}", log_file)

        _log("공모전 레이더 일일 자동화 종료.", log_file)
        return 0
    finally:
        release_lock()


def main() -> None:
    parser = argparse.ArgumentParser(description="공모전 레이더 매일 1회 자동 수집·심층분석·배포·카톡 알림")
    parser.add_argument("--force", action="store_true", help="오늘 이미 실행했더라도 state.json 무시하고 강제 실행")
    parser.add_argument("--dry-run", action="store_true", help="카톡 발송·git push·state 저장 없이 미리보기 실행")
    parser.add_argument("--skip-collect", action="store_true", help="수집/분석 생략하고 정적 배포·카톡만 테스트")
    parser.add_argument("--skip-kakao", action="store_true", help="카카오톡 발송 생략")
    parser.add_argument("--skip-git", action="store_true", help="GitHub Pages push 생략")
    parser.add_argument("--max-items", type=int, default=12, help="소스당 최대 신규 수집 건수 (기본 12)")
    args = parser.parse_args()

    rc = run_daily(
        force=args.force,
        dry_run=args.dry_run,
        skip_collect=args.skip_collect,
        skip_kakao=args.skip_kakao,
        skip_git=args.skip_git,
        max_items_per_source=args.max_items,
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
