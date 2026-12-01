from __future__ import annotations

import json
import re
from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup

from backend.config import HTTP_HEADERS
from backend.database import get_conn, init_db, update_contest_ai_policy, utcnow_iso
from backend.worker.llm_client import OpenCodeDeepSeekClient

AI_POLICY_SYSTEM_PROMPT = """당신은 대한민국 및 글로벌 공모전의 'AI(생성형 AI / 머신러닝) 활용 규정' 전문 분석가입니다.
입력으로 여러 공모전의 제목, 주최, 요약, 그리고 수집된 상세 본문(및 AI 관련 발췌 문구)이 주어집니다.
각 공모전에 대해 아래 4가지 중 정확히 하나의 `ai_policy`와 구체적인 한국어 근거 `ai_policy_note`를 판정해 JSON 배열로 반환하세요.

[4단계 분류 기준 — 엄격히 적용]
1. "required" (AI 필수):
   - 공모전 주제 자체가 AI 모델/에이전트 개발, 생성형 AI 영상·포스터·음원·콘텐츠 제작, AI 활용 서비스/아이디어 구현이거나 AI 활용이 필수 조건인 경우.
2. "allowed" (AI 허용 / 부분 허용):
   - 공고에 AI 도구 활용 가능/권장/일부 허용/AI 사용 시 도구·프롬프트 표기 의무 등이 명시된 경우,
   - 또는 소프트웨어/앱 해커톤·창업/비즈니스 모델·데이터 활용 경진대회 등에서 AI 도구 활용이 명시적 금지 없이 허용되는 경우.
3. "prohibited" (AI 금지):
   - 공고에 "생성형 AI 사용 금지", "AI 제작물 심사 제외/실격/수상 취소", "AI를 활용한 작품 불가"가 명시된 경우,
   - 또는 신춘문예·순수문학·동화쓰기·어린이 미술·직접 연주/노래자랑·전통 공예 실물 제작 등 순수 인간 창작/실연만 인정하고 AI 생성물을 배제하는 성격이 명백한 경우.
4. "unspecified" (명시 없음 / 확인 필요):
   - 본문에 AI 허용·금지 규정이 전혀 없고, 디자인·영상·아이디어·건축·지원사업 등 주최사 정책에 따라 달라질 수 있어 단정하기 어려운 경우 (억지로 추측하지 말고 솔직하게 unspecified로 분류!).

[출력 JSON 스키마 — 반드시 JSON 배열 [...] 만 출력]
[
  {
    "contest_id": 123,
    "ai_policy": "required | allowed | prohibited | unspecified",
    "ai_policy_note": "판정 근거를 1문장으로 명확히 설명 (예: 공고문에 생성형 AI 활용 시 도구명 표기 조건으로 허용 명시 / 생성형 AI 영상 제작이 필수 주제 / 순수 창작 문학 공모로 AI 생성물 금지 성격 / 공고 본문에 AI 활용 규정 미기재)"
  }
]
"""

AI_KEYWORDS = [
    "ai", "인공지능", "생성형", "챗gpt", "chatgpt", "llm", "딥러닝", "머신러닝",
    "미드저니", "프롬프트", "순수 창작", "직접 창작", "표절", "저작권", "유의사항", "심사 제외", "실격",
]


def _extract_ai_relevant_snippets(text: str, max_chars: int = 1600) -> str:
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    matched = [ln for ln in lines if any(k in ln.lower() for k in AI_KEYWORDS)]
    head = "\n".join(lines[:12])
    if matched:
        snips = "\n".join(dict.fromkeys(matched[:15]))
        combined = f"[AI/규정 관련 발췌]\n{snips}\n\n[본문 요약]\n{head}"
        return combined[:max_chars]
    return "\n".join(lines)[:max_chars]


def _fetch_detail_snippet(url: str, sess: requests.Session) -> str:
    if not url or not url.startswith("http"):
        return ""
    try:
        r = sess.get(url, timeout=8)
        if r.status_code != 200:
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "svg"]):
            tag.decompose()
        txt = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
        return _extract_ai_relevant_snippets(txt, max_chars=1400)
    except Exception:
        return ""


def analyze_ai_policy_batch(
    only_unanalyzed: bool = True,
    fetch_missing_pages: bool = False,
    batch_size: int = 8,
    limit: int = 300,
) -> Dict[str, Any]:
    init_db()
    client = OpenCodeDeepSeekClient()
    sess = requests.Session()
    sess.headers.update(HTTP_HEADERS)

    with get_conn() as conn:
        if only_unanalyzed:
            rows = conn.execute(
                """
                SELECT c.id, c.title, c.organizer, c.categories_json, c.summary_3lines_json,
                       c.apply_url, c.deep_detail_json, c.primary_source_id,
                       (SELECT r.raw_body FROM raw_items r WHERE r.detail_url = c.apply_url ORDER BY r.id DESC LIMIT 1) AS raw_body
                FROM contests c
                WHERE c.is_active = 1 AND (c.ai_policy_note IS NULL OR c.ai_policy_note = '')
                ORDER BY c.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.id, c.title, c.organizer, c.categories_json, c.summary_3lines_json,
                       c.apply_url, c.deep_detail_json, c.primary_source_id,
                       (SELECT r.raw_body FROM raw_items r WHERE r.detail_url = c.apply_url ORDER BY r.id DESC LIMIT 1) AS raw_body
                FROM contests c
                WHERE c.is_active = 1
                ORDER BY c.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    summary: Dict[str, Any] = {
        "started_at": utcnow_iso(),
        "targets": len(rows),
        "batches": 0,
        "updated": 0,
        "counts": {"required": 0, "allowed": 0, "prohibited": 0, "unspecified": 0},
        "errors": [],
    }

    payload_all: List[Dict[str, Any]] = []
    for row in rows:
        raw_body = row["raw_body"] or ""
        deep_raw = row["deep_detail_json"] or ""
        context_text = ""
        if deep_raw.strip().startswith("{"):
            try:
                dd = json.loads(deep_raw)
                context_text = json.dumps(
                    {
                        "overview": dd.get("overview", ""),
                        "eligibility": dd.get("eligibility", []),
                        "tips_and_warnings": dd.get("tips_and_warnings", []),
                        "how_to_apply": dd.get("how_to_apply", ""),
                    },
                    ensure_ascii=False,
                )[:1400]
            except Exception:
                pass
        if not context_text:
            context_text = _extract_ai_relevant_snippets(raw_body, max_chars=1400)
        if fetch_missing_pages and len(context_text) < 250:
            fetched = _fetch_detail_snippet(row["apply_url"], sess)
            if fetched:
                context_text = f"{context_text}\n{fetched}"[:1500]

        payload_all.append(
            {
                "contest_id": row["id"],
                "source": row["primary_source_id"],
                "title": row["title"],
                "organizer": row["organizer"],
                "categories": json.loads(row["categories_json"] or "[]"),
                "summary": json.loads(row["summary_3lines_json"] or "[]"),
                "detail_excerpt": context_text,
            }
        )

    for i in range(0, len(payload_all), batch_size):
        chunk = payload_all[i : i + batch_size]
        try:
            parsed, _ = client.complete_json(
                system_prompt=AI_POLICY_SYSTEM_PROMPT,
                user_prompt=json.dumps(chunk, ensure_ascii=False, indent=2),
                task_type="ai_policy",
                items_count=len(chunk),
                timeout_sec=120,
            )
            if isinstance(parsed, dict):
                parsed = parsed.get("items") or parsed.get("results") or [parsed]
            if not isinstance(parsed, list):
                raise ValueError("Expected JSON list from DeepSeek AI policy analyzer")

            summary["batches"] += 1
            for item in parsed:
                if not isinstance(item, dict) or "contest_id" not in item:
                    continue
                cid = int(item["contest_id"])
                pol = str(item.get("ai_policy") or "unspecified").strip().lower()
                if pol not in ("required", "allowed", "prohibited", "unspecified"):
                    pol = "unspecified"
                note = str(item.get("ai_policy_note") or "").strip()
                update_contest_ai_policy(cid, pol, note)
                summary["updated"] += 1
                summary["counts"][pol] += 1
        except Exception as exc:
            summary["errors"].append(f"Batch {i // batch_size + 1} failed: {exc}")

    summary["finished_at"] = utcnow_iso()
    return summary
