from __future__ import annotations

import json
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from backend.config import (
    BASE_DIR,
    KAKAO_CLIENT_SECRET,
    KAKAO_REST_API_KEY,
    KAKAO_TOKENS_PATH,
    SITE_PUBLIC_URL,
)

KAKAO_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
KAKAO_MEMO_SEND_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"

# KakaoTalk text template official safe limit is 200 chars
MAX_TEXT_LEN = 195


class KakaoAuthError(RuntimeError):
    pass


def load_tokens(tokens_path: Optional[Path] = None) -> Dict[str, Any]:
    path = tokens_path or KAKAO_TOKENS_PATH
    if not path.exists():
        raise KakaoAuthError(
            f"카카오 토큰 파일({path.name})이 없습니다. 먼저 `python setup_kakao.py`로 최초 1회 인증을 완료해 주세요."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def save_tokens(tokens: Dict[str, Any], tokens_path: Optional[Path] = None) -> None:
    path = tokens_path or KAKAO_TOKENS_PATH
    path.write_text(json.dumps(tokens, ensure_ascii=False, indent=2), encoding="utf-8")


def refresh_access_token(tokens_path: Optional[Path] = None) -> str:
    """
    Refresh Kakao access_token using stored refresh_token.
    Automatically persists the new refresh_token if Kakao returns a rotated one.
    """
    if not KAKAO_REST_API_KEY:
        raise KakaoAuthError(".env에 KAKAO_REST_API_KEY가 설정되어 있지 않습니다.")

    tokens = load_tokens(tokens_path)
    refresh_token = (tokens.get("refresh_token") or "").strip()
    if not refresh_token:
        raise KakaoAuthError("kakao_tokens.json에 refresh_token이 없습니다. `python setup_kakao.py`를 다시 실행하세요.")

    payload = {
        "grant_type": "refresh_token",
        "client_id": KAKAO_REST_API_KEY,
        "refresh_token": refresh_token,
    }
    if KAKAO_CLIENT_SECRET:
        payload["client_secret"] = KAKAO_CLIENT_SECRET

    resp = requests.post(KAKAO_TOKEN_URL, data=payload, timeout=15)
    if resp.status_code != 200:
        raise KakaoAuthError(f"카카오 토큰 갱신 실패 (HTTP {resp.status_code}): {resp.text[:300]}")

    data = resp.json()
    new_access = (data.get("access_token") or "").strip()
    if not new_access:
        raise KakaoAuthError(f"카카오 토큰 응답에 access_token이 없습니다: {data}")

    now_ts = int(time.time())
    tokens["access_token"] = new_access
    if data.get("expires_in"):
        tokens["expires_at"] = now_ts + int(data["expires_in"])
    # Rotate refresh_token automatically when Kakao issues a new one (within 1 month of expiry)
    if data.get("refresh_token"):
        tokens["refresh_token"] = data["refresh_token"]
        if data.get("refresh_token_expires_in"):
            tokens["refresh_token_expires_at"] = now_ts + int(data["refresh_token_expires_in"])
    tokens["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_tokens(tokens, tokens_path)
    return new_access


def send_kakao_text(
    text: str,
    button_title: str = "공모전 레이더 보기",
    url: Optional[str] = None,
    access_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Send a single text memo to KakaoTalk '나와의 채팅'."""
    token = access_token or refresh_access_token()
    target_url = (url or SITE_PUBLIC_URL or "http://127.0.0.1:8000").strip()
    template_obj = {
        "object_type": "text",
        "text": text[:200],
        "link": {
            "web_url": target_url,
            "mobile_web_url": target_url,
        },
        "button_title": button_title[:20],
    }

    resp = requests.post(
        KAKAO_MEMO_SEND_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
        },
        data={"template_object": json.dumps(template_obj, ensure_ascii=False)},
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"카카오톡 발송 실패 (HTTP {resp.status_code}): {resp.text[:300]}")
    return resp.json()


def _ai_tag(ai_policy: str) -> str:
    return {
        "required": "[AI필수]",
        "allowed": "[AI허용]",
        "prohibited": "[AI금지]",
    }.get((ai_policy or "").lower(), "[공모전]")


def _short_prize(item: Dict[str, Any]) -> str:
    pb = item.get("prize_breakdown") or []
    if isinstance(pb, str):
        try:
            pb = json.loads(pb)
        except Exception:
            pb = []
    if isinstance(pb, list) and pb:
        first = pb[0]
        if isinstance(first, dict):
            rk = str(first.get("rank") or "").strip()
            amt = str(first.get("amount") or "").strip()
            if rk and amt:
                return f"{rk} {amt}"[:28]
            if amt:
                return amt[:28]
    ps = str(item.get("prize_summary") or "").strip()
    return ps[:28] if ps else ""


SECTOR_PRIORITY = [
    ("영상/콘텐츠", "영상/콘텐츠"),
    ("디자인", "디자인"),
    ("창업", "창업·서비스"),
    ("정책/아이디어", "정책·아이디어"),
    ("문학/예술", "문학·예술"),
    ("건축/공간", "건축·공간"),
    ("R&D", "R&D·지원"),
    ("지원사업", "지원사업"),
    ("AI/IT", "AI/IT·개발"),
]


def _primary_sector(item: Dict[str, Any]) -> str:
    cats = item.get("categories") or []
    if isinstance(cats, str):
        try:
            cats = json.loads(cats)
        except Exception:
            cats = []
    cat_set = {str(c).strip() for c in cats if str(c).strip()}
    for raw_cat, display_name in SECTOR_PRIORITY:
        if raw_cat in cat_set:
            return display_name
    return "기타"


def _clean_title(title: str) -> str:
    import re
    t = str(title or "").strip()
    # Remove redundant trailing English parenthetical if Korean title already precedes it
    t = re.sub(r"\s*\([A-Za-z0-9\s\-:'&.,!+/]+\)\s*$", "", t).strip()
    return t


def _compact_krw(text: str) -> str:
    import re
    def _repl(m: re.Match) -> str:
        num = int(m.group(1).replace(",", ""))
        if num >= 10000 and num % 10000 == 0:
            return f"{num // 10000:,}만원"
        return m.group(0)
    t = re.sub(r"(\d{1,3}(?:,\d{3})+)\s*원", _repl, str(text or ""))
    t = t.replace("만 원", "만원")
    return t


def _trim_at_clause(text: str, max_len: int) -> str:
    """Shorten at natural clause/word boundary without leaving awkward trailing '..'."""
    t = " ".join(str(text or "").split()).strip()
    if len(t) <= max_len:
        return t
    # Try cutting at natural Korean punctuation / delimiters first
    for sep in [", ", " / ", " · ", " 및 ", " (", " - "]:
        idx = t.rfind(sep, 0, max_len + 1)
        if idx >= max_len // 2:
            return t[:idx].strip(" ,·/-")
    # Cut at last space
    idx = t.rfind(" ", 0, max_len + 1)
    if idx >= max_len // 2:
        return t[:idx].strip(" ,·/-")
    return t[:max_len].strip()


def _compact_prizes(item: Dict[str, Any], max_len: int = 44) -> str:
    pb = item.get("prize_breakdown") or []
    if isinstance(pb, str):
        try:
            pb = json.loads(pb)
        except Exception:
            pb = []
    if isinstance(pb, list) and pb:
        parts = []
        for p in pb[:3]:
            if not isinstance(p, dict):
                continue
            rk = str(p.get("rank") or "").strip()
            amt = _compact_krw(str(p.get("amount") or "").strip())
            if rk and amt:
                piece = f"{rk} {amt}" if rk not in amt else amt
            else:
                piece = amt or rk
            if piece:
                parts.append(piece)
        joined = " / ".join(parts)
        if joined:
            return _trim_at_clause(joined, max_len)
    ps = _compact_krw(str(item.get("prize_summary") or "").strip())
    if ps:
        return _trim_at_clause(ps, max_len)
    return ""


def _short_dday(item: Dict[str, Any]) -> str:
    if item.get("is_rolling"):
        return "상시"
    dl = (item.get("deadline_date") or "").strip()
    if not dl:
        return ""
    try:
        diff = (datetime.strptime(dl[:10], "%Y-%m-%d").date() - date.today()).days
        if diff == 0:
            return "오늘마감"
        if diff > 0:
            return f"D-{diff}"
        return "마감"
    except Exception:
        return ""


def _clean_source(name: str) -> str:
    import re
    return re.sub(r"\s*\([^)]*\)", "", str(name or "")).strip()


def _format_contest_block(idx: int, it: Dict[str, Any], compact: bool = False) -> str:
    title = _trim_at_clause(_clean_title(it.get("title", "")), 28 if compact else 36)
    dday = _short_dday(it)
    head = f"{idx}. {title}" + (f" ({dday})" if dday else "")

    lines = [head]
    deliv = _trim_at_clause(it.get("deliverable_detail") or "", 28 if compact else 38)
    if deliv:
        lines.append(f"- 제작: {deliv}")

    prize = _compact_prizes(it, max_len=34 if compact else 44)
    if prize:
        lines.append(f"- 상금: {prize}")

    elig = _trim_at_clause(it.get("eligibility_detail") or "", 30)
    if not compact and elig:
        lines.append(f"- 자격: {elig}")

    if len(lines) == 1:
        src = _clean_source(it.get("primary_source_name", ""))
        lines.append(f"- 출처: {src or '공식 사이트'} (상세 요강 확인)")

    return "\n".join(lines)


KAKAO_COMPOSER_PROMPT = """당신은 카카오톡 '나에게 보내기' 공모전 브리핑 카피라이터입니다.
입력된 부문별 공모전 목록을 아래 규칙에 맞춰 **문장이 절대 중간에 끊기지 않고(`..`, `...` 절대 금지!) 핵심이 100% 완결된** 카카오톡 말풍선 배열(JSON 문자열 배열)로 작성하세요.

[필수 규칙]
1. 각 말풍선은 반드시 **공백·줄바꿈 포함 190자 이하**여야 합니다 (카카오 200자 제한).
2. **말줄임표(`..`, `...`, `…`)를 절대 쓰지 마세요.** 긴 표현은 뜻을 살려 자연스러운 짧은 명사구/완결 문장으로 깔끔하게 요약하세요.
   - 금액은 간결하게: `100,000원` → `10만원`, `총상금 $30,000 (약 4,200만 원)` → `총 $30,000(약 4,200만원)`
   - 영문 중복 괄호 제거: `Twilio Voice AI 해커톤 (Twilio Voice AI Hackathon)` → `Twilio Voice AI 해커톤`
3. **부문별로 말풍선을 분리**하세요. 각 말풍선 첫 줄은 `[AI필수 | 부문명] YYYY-MM-DD (N건)` 형식으로 시작하세요.
   - 한 부문에 공고가 여러 개여서 190자를 넘을 것 같으면, 무리하게 자르지 말고 `[AI필수 | 부문명 2]`로 말풍선을 깔끔하게 나누세요 (최대 6통).
4. PC 카카오톡 이모지 깨짐 방지를 위해 이모지를 쓰지 말고 `- 제작:`, `- 상금:`, `- 자격:` 텍스트 태그를 쓰세요.
   - 공고에 정보가 비어 있으면 `- 출처: 사이트명 (상세 요강 확인)`처럼 자연스럽게 적으세요.
5. 반드시 JSON 문자열 배열 `["말풍선1", "말풍선2"]` 만 출력하세요 (설명·마크다운 금지).
"""


def _compose_with_deepseek(
    grouped: Dict[str, List[Dict[str, Any]]],
    ordered_sectors: List[str],
    today_s: str,
    filter_label: str,
    max_messages: int,
) -> Optional[List[str]]:
    try:
        from backend.worker.llm_client import OpenCodeDeepSeekClient

        payload = {
            "date": today_s,
            "filter_label": filter_label or "AI필수",
            "max_messages": max_messages,
            "sectors": [
                {
                    "sector": sec,
                    "contests": [
                        {
                            "title": _clean_title(it.get("title", "")),
                            "dday": _short_dday(it),
                            "source": _clean_source(it.get("primary_source_name", "")),
                            "deliverable": str(it.get("deliverable_detail") or "").strip(),
                            "prizes": _compact_prizes(it, max_len=80),
                            "eligibility": str(it.get("eligibility_detail") or "").strip(),
                        }
                        for it in grouped[sec]
                    ],
                }
                for sec in ordered_sectors
            ],
        }
        client = OpenCodeDeepSeekClient()
        parsed, _ = client.complete_json(
            system_prompt=KAKAO_COMPOSER_PROMPT,
            user_prompt=json.dumps(payload, ensure_ascii=False),
            task_type="kakao_compose",
            items_count=sum(len(grouped[s]) for s in ordered_sectors),
            timeout_sec=60,
        )
        if isinstance(parsed, dict):
            parsed = parsed.get("messages") or parsed.get("results")
        if not isinstance(parsed, list) or not parsed:
            return None

        cleaned: List[str] = []
        for m in parsed[:max_messages]:
            s = str(m or "").strip()
            if not s or len(s) > 198 or ".." in s or "…" in s:
                return None
            cleaned.append(s)
        return cleaned if cleaned else None
    except Exception:
        return None


def format_daily_messages(
    new_items: List[Dict[str, Any]],
    total_active: int = 0,
    run_date: Optional[str] = None,
    max_messages: int = 6,
    filter_label: str = "",
    total_new_before_filter: Optional[int] = None,
    use_llm: bool = True,
) -> List[str]:
    """
    Style A: Group new contests by sector (부문별 말풍선 1통씩 분리) with complete,
    zero-ellipsis sentences via DeepSeek V4.1 (with clean clause-boundary fallback),
    strictly obeying KakaoTalk's 200-char limit (<=195 chars).
    """
    today_s = run_date or date.today().isoformat()
    prefix = f"{filter_label} " if filter_label else ""
    if not new_items:
        extra = (
            f"오늘 전체 신규 {total_new_before_filter}건 / 누적 {total_active:,}건"
            if total_new_before_filter is not None
            else f"현재 전체 {total_active:,}건 관리 중"
        )
        msg = (
            f"[공모전 레이더] {today_s}\n"
            f"오늘 체크 완료! {prefix}신규 0건\n"
            f"({extra})\n"
            f"새 {prefix}공모전이 올라오면 바로 알려드릴게요."
        )
        return [msg[:MAX_TEXT_LEN]]

    # Group contests by primary sector preserving priority order
    sector_order = [disp for _, disp in SECTOR_PRIORITY] + ["기타"]
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for it in new_items:
        sec = _primary_sector(it)
        grouped.setdefault(sec, []).append(it)

    ordered_sectors = [s for s in sector_order if s in grouped]

    # Prefer DeepSeek V4.1 clean complete-sentence composition (zero '..' cut-offs)
    if use_llm:
        llm_msgs = _compose_with_deepseek(
            grouped=grouped,
            ordered_sectors=ordered_sectors,
            today_s=today_s,
            filter_label=filter_label,
            max_messages=max_messages,
        )
        if llm_msgs:
            return llm_msgs

    messages: List[str] = []
    included_total = 0
    tag_prefix = f"{filter_label} | " if filter_label else ""

    for sec in ordered_sectors:
        if len(messages) >= max_messages:
            break
        sec_items = grouped[sec]
        compact = len(sec_items) >= 2
        header = f"[{tag_prefix}{sec}] {today_s} ({len(sec_items)}건)"
        cur = header
        part_num = 1

        for idx, it in enumerate(sec_items, 1):
            block = _format_contest_block(idx, it, compact=compact)
            candidate = f"{cur}\n\n{block}"
            if len(candidate) <= MAX_TEXT_LEN:
                cur = candidate
                included_total += 1
            else:
                block_c = _format_contest_block(idx, it, compact=True)
                cand_c = f"{cur}\n\n{block_c}"
                if len(cand_c) <= MAX_TEXT_LEN:
                    cur = cand_c
                    included_total += 1
                else:
                    if cur != header:
                        messages.append(cur)
                    if len(messages) >= max_messages:
                        cur = ""
                        break
                    part_num += 1
                    sub_hdr = f"[{tag_prefix}{sec} {part_num}]"
                    cand_new = f"{sub_hdr}\n\n{block_c}"
                    cur = _trim_at_clause(cand_new, MAX_TEXT_LEN)
                    included_total += 1

        if cur and len(messages) < max_messages:
            messages.append(cur)

    remaining = len(new_items) - included_total
    if remaining > 0 and messages:
        tail = f"\n외 {prefix}신규 {remaining}건은 사이트 확인"
        if len(messages[-1]) + len(tail) <= MAX_TEXT_LEN:
            messages[-1] = messages[-1] + tail

    return messages


def send_daily_contest_notification(
    new_items: List[Dict[str, Any]],
    total_active: int = 0,
    run_date: Optional[str] = None,
    url: Optional[str] = None,
    dry_run: bool = False,
    filter_label: str = "",
    total_new_before_filter: Optional[int] = None,
) -> Dict[str, Any]:
    messages = format_daily_messages(
        new_items=new_items,
        total_active=total_active,
        run_date=run_date,
        filter_label=filter_label,
        total_new_before_filter=total_new_before_filter,
    )
    if dry_run:
        return {"ok": True, "dry_run": True, "sent_count": 0, "messages": messages}

    access_token = refresh_access_token()
    sent = 0
    for i, msg in enumerate(messages):
        btn = "공모전 레이더 보기" if i == len(messages) - 1 else f"전체 보기 ({i + 1}/{len(messages)})"
        send_kakao_text(text=msg, button_title=btn, url=url, access_token=access_token)
        sent += 1
        if i < len(messages) - 1:
            time.sleep(0.4)
    return {"ok": True, "dry_run": False, "sent_count": sent, "messages": messages}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="카카오톡 나에게 보내기 테스트 발송")
    parser.add_argument("--test", action="store_true", help="테스트 메시지 1통 발송")
    parser.add_argument("--dry-run", action="store_true", help="발송하지 않고 포맷 미리보기만 출력")
    args = parser.parse_args()

    if args.dry_run:
        sample = [
            {
                "title": "2026 생성형 AI 숏폼 공모전",
                "ai_policy": "required",
                "deadline_date": date.today().isoformat(),
                "prize_breakdown": [{"rank": "대상", "amount": "500만원"}],
                "deliverable_detail": "60초 세로 숏폼 영상(MP4)",
            }
        ]
        for idx, m in enumerate(format_daily_messages(sample, total_active=1571), 1):
            print(f"--- MSG #{idx} ({len(m)}자) ---\n{m}\n")
    elif args.test:
        res = send_kakao_text(
            text=f"[공모전 레이더] {date.today().isoformat()}\n카카오톡 알림 연동 테스트 성공!\n매일 오전 8시 신규 공모전을 알려드릴게요.",
            button_title="공모전 레이더 보기",
        )
        print("테스트 발송 완료:", res)
    else:
        parser.print_help()
