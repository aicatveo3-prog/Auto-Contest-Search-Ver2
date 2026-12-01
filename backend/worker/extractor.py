from __future__ import annotations

import json
import re
from datetime import date
from typing import Any, Dict, List, Tuple

from backend.models import NormalizedContest
from backend.worker.llm_client import OpenCodeDeepSeekClient

SYSTEM_PROMPT = f"""당신은 대한민국 공공기관·창업·콘텐츠·IT 공모전 전문 데이터 정제 AI입니다.
오늘 날짜는 {date.today().isoformat()} 입니다.
입력으로 여러 건의 원시 공고 데이터(JSON 배열)가 주어집니다. 각 공고를 분석하여 반드시 동일한 개수의 JSON 배열로 반환하세요.

[핵심 판별 기준 — is_valid_contest]
- true로 채택할 대상:
  1) 국내외 아이디어/영상/디자인/콘텐츠/문학/건축/데이터/AI/SW 공모전 및 경진대회, 해커톤 (Kaggle, Devpost, DACON, DAKER, 이벤터스, 온오프믹스, 홀라 등의 IT/AI 대회·해커톤 포함)
  2) 예비창업자·스타트업·창작자·기업 대상 공모형 지원사업/입주기업 모집/작가 공모
- false로 제외할 대상:
  1) 단순 시스템 점검·오픈API 포트 안내·일반 행정 공지·보도자료·카드뉴스(이미 끝난 행사 후기)
  2) 단순 설문조사/수요조사, 시설 단순 대관, 일반 채용 공고, 단순 유료 강의/세미나/네트워킹/참관객 모집

[영문 글로벌 공고 처리 규칙 (Kaggle / Devpost 등)]
- 입력이 영어라도 `summary_3lines`, `prize_summary`, `target_audience`, `tags`는 반드시 자연스러운 한국어로 작성하세요.
- `title`은 이해하기 쉽게 한국어 번역 또는 `원제 (한국어 요약명)` 형태로 깔끔하게 정리하세요.
- 달러($) 상금인 경우 `prize_total_krw`는 대략 환율 1,400원 기준으로 환산한 정수를 넣고, `prize_summary`에 원화/달러를 함께 표기하세요(예: 총상금 $50,000, 약 7,000만 원).

[출력 JSON 스키마 — 반드시 JSON 배열 [...] 만 출력, 마크다운 설명 금지]
[
  {{
    "item_key": "입력의 item_key 그대로 복사",
    "is_valid_contest": true,
    "rejection_reason": "false일 때만 간단한 사유(true면 빈 문자열)",
    "title": "깔끔하게 정제된 공고 제목 (불필요한 접두/접미어 제거)",
    "organizer": "주최 또는 주관 기관명",
    "categories": ["AI/IT", "창업", "디자인", "영상/콘텐츠", "정책/아이디어", "건축/공간", "문학/예술", "지원사업", "R&D" 중 1~2개],
    "target_audience": ["대학생", "일반인", "청소년", "스타트업/예비창업자", "중소기업", "창작자/예술인", "제한없음" 중 해당 항목],
    "start_date": "YYYY-MM-DD 또는 null",
    "deadline_date": "YYYY-MM-DD 또는 null (상시모집이면 null)",
    "is_rolling": false,
    "prize_total_krw": 정수 원화 금액(예: 50000000) 또는 알 수 없으면 null,
    "prize_summary": "상금/지원금 요약 한 줄 (없으면 빈 문자열)",
    "summary_3lines": [
      "1줄: 무엇을 공모/지원하는지 핵심 주제",
      "2줄: 누가 참여할 수 있는지 대상 및 자격",
      "3줄: 주요 혜택/상금 또는 제출 방식"
    ],
    "tags": ["핵심키워드1", "핵심키워드2", "핵심키워드3"],
    "confidence_score": 0.0~1.0,
    "ai_policy": "required | allowed | prohibited | unspecified 중 하나",
    "ai_policy_note": "AI 활용 규정에 대한 근거 1줄 설명 (예: 생성형 AI 영상 제작 필수 / AI 도구 보조 활용 허용 / 순수 창작물만 인정·AI 사용 금지 / 공고문에 AI 규정 미기재)"
  }}
]

[ai_policy 판정 기준]
- "required": AI 모델·에이전트 개발, 생성형 AI 영상/이미지/음원 제작 등 AI 활용이 핵심 주제이거나 필수 조건인 경우
- "allowed": AI 도구 사용이 명시적으로 허용·권장되거나(출처/프롬프트 표기 조건 포함), 해커톤·SW개발·아이디어·창업 등 AI 활용이 자연스럽게 허용되는 경우
- "prohibited": 공고문에 생성형 AI 사용 금지·AI 제작물 심사 제외/수상 취소·순수 직접 창작(문학 신춘문예·손그림·전통공예·수기 등 AI 금지)이 명시되었거나 명백히 금지되는 경우
- "unspecified": 원문에 AI 사용 허용/금지 여부가 명시되어 있지 않아 주최 측 확인이 필요한 경우
"""


def _sanitize_date(val: Any) -> str | None:
    if not val or not isinstance(val, str):
        return None
    m = re.search(r"(202\d|203\d)[.\-/](\d{1,2})[.\-/](\d{1,2})", val)
    if not m:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def extract_batch_with_deepseek(
    client: OpenCodeDeepSeekClient,
    raw_rows: List[Dict[str, Any]],
) -> Tuple[List[NormalizedContest], Dict[str, Any]]:
    payload_items = []
    url_map: Dict[str, str] = {}
    for row in raw_rows:
        key = f"{row['source_id']}:{row['external_id']}"
        url_map[key] = row["detail_url"]
        payload_items.append(
            {
                "item_key": key,
                "source_name": row.get("source_id", ""),
                "raw_title": row.get("raw_title", ""),
                "organizer_hint": row.get("organizer_hint", ""),
                "period_hint": row.get("period_hint", ""),
                "category_hint": row.get("category_hint", ""),
                "detail_url": row.get("detail_url", ""),
                "raw_body": (row.get("raw_body") or "")[:1800],
            }
        )

    user_prompt = json.dumps(payload_items, ensure_ascii=False, indent=2)
    parsed, meta = client.complete_json(
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        task_type="extract",
        items_count=len(payload_items),
        timeout_sec=120,
    )

    if isinstance(parsed, dict):
        parsed = parsed.get("items") or parsed.get("results") or [parsed]
    if not isinstance(parsed, list):
        raise ValueError(f"Expected list from DeepSeek extractor, got {type(parsed)}")

    results: List[NormalizedContest] = []
    for obj in parsed:
        if not isinstance(obj, dict):
            continue
        key = str(obj.get("item_key") or "")
        obj["start_date"] = _sanitize_date(obj.get("start_date"))
        obj["deadline_date"] = _sanitize_date(obj.get("deadline_date"))
        if not obj.get("apply_url") and key in url_map:
            obj["apply_url"] = url_map[key]
        # Ensure prize_total_krw is int or None
        pt = obj.get("prize_total_krw")
        if isinstance(pt, str):
            digits = re.sub(r"[^\d]", "", pt)
            obj["prize_total_krw"] = int(digits) if digits else None
        elif isinstance(pt, float):
            obj["prize_total_krw"] = int(pt)
        elif not isinstance(pt, int):
            obj["prize_total_krw"] = None

        try:
            results.append(NormalizedContest(**obj))
        except Exception:
            # Minimal fallback if a field has unexpected type
            results.append(
                NormalizedContest(
                    item_key=key,
                    is_valid_contest=bool(obj.get("is_valid_contest", True)),
                    rejection_reason=str(obj.get("rejection_reason") or ""),
                    title=str(obj.get("title") or "제목 없음"),
                    organizer=str(obj.get("organizer") or "미상"),
                    apply_url=url_map.get(key, ""),
                    confidence_score=0.5,
                )
            )
    return results, meta
