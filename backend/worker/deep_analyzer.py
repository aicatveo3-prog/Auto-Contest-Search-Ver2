from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from backend.worker.doc_parser import fetch_and_extract_contest_docs, parse_document_bytes
from backend.worker.llm_client import OpenCodeDeepSeekClient

DEEP_SYSTEM_PROMPT = """당신은 대한민국 공모전·정부지원사업 공고문 전문 분석 AI입니다.
웹 상세 본문, 첨부 공고문(PDF/HWP/HWPX/DOCX) 전문, 그리고 첨부된 포스터/스캔 이미지를 모두 꼼꼼히 읽고,
참가자가 공고문을 직접 열어보지 않아도 지원 준비를 완벽히 할 수 있도록 아래 JSON 스키마로 상세 요강을 정리하세요.

[원칙]
- 원문/첨부문서/포스터에 실제로 있는 내용만 정확히 기재하고, 없는 내용은 절대 지어내지 말고 빈 배열([])이나 빈 문자열("")로 두세요.
- 날짜, 금액, 배점, 제출 양식, 지원 제외 사유, 전화번호/이메일은 원문의 숫자와 조건을 최대한 구체적으로 살려주세요.
- 반드시 아래 JSON 객체 하나만 출력하세요 (마크다운 설명 금지).

{
  "overview": "공모/사업의 핵심 목적과 내용을 2~4문장으로 명확히 요약",
  "eligibility_short": "첫페이지 카드용 참가 자격 1줄 명확 요약 (예: 만 19~34세 청년 누구나, 개인 또는 4인 이하 팀)",
  "deliverable": "첫페이지 카드용 제작·제출물 1줄 명확 요약 — 참가자가 정확히 무엇을 만들어 내야 하는지 (예: 30초~2분 세로 숏폼 영상 MP4 + 기획안)",
  "eligibility": ["지원 자격 조건 1", "지원 자격 조건 2"],
  "exclusions": ["지원 제외 대상 / 결격 사유 1 (없으면 빈 배열)"],
  "schedule": [
    {"stage": "접수 기간", "date": "2026-11-16 ~ 2026-11-30"},
    {"stage": "심사 / 발표 / 시상 등", "date": "원문에 기재된 날짜"}
  ],
  "prizes": [
    {"rank": "대상 / 지원 한도 등", "amount": "금액 또는 혜택", "note": "선정 팀 수·자부담 등 부가조건"}
  ],
  "evaluation_criteria": [
    {"criterion": "심사 항목명", "weight": "배점 또는 비중 (예: 30점)"}
  ],
  "required_documents": ["필수 제출 서류 1", "필수 제출 서류 2"],
  "how_to_apply": "접수처(URL/이메일/시스템명)와 제출 형식(파일 규격·분량 등) 구체적 안내",
  "contact": "담당 기관·부서, 전화번호, 이메일",
  "tips_and_warnings": ["유의사항 / 저작권 / 중복지원 금지 / 합격 팁 등"],
  "key_highlights": ["핵심 요약 1줄", "핵심 요약 2줄", "핵심 요약 3줄"],
  "ai_policy": "required | allowed | prohibited | unspecified 중 하나 (공고문·첨부문서·포스터의 AI 활용/금지/표기의무 조항을 정밀 확인)",
  "ai_policy_note": "원문/첨부문서 근거 기반 AI 활용 규정 구체적 설명 1~2문장"
}
"""


def _cleanup_files(paths: List[str]) -> None:
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.unlink(p)
        except Exception:
            pass


def analyze_contest_deep(
    client: OpenCodeDeepSeekClient,
    title: str,
    organizer: str,
    detail_url: str,
    existing_body: str = "",
    uploaded_file: Optional[Tuple[str, bytes]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """
    Runs deep analysis on a contest by reading:
    1) Its detail webpage + allowed attachments (PDF/HWP/HWPX/DOCX/ZIP) + poster image, OR
    2) A user-uploaded attachment file (PDF/HWP/HWPX/DOCX/ZIP/Image).
    Returns (deep_detail_dict, attachments_list, llm_meta).
    """
    temp_images: List[str] = []
    attachments_meta: List[Dict[str, Any]] = []
    analyzed_sources: List[str] = []
    sections: List[str] = [
        f"공고명: {title}",
        f"주최/주관: {organizer}",
        f"공식 URL: {detail_url}",
    ]

    try:
        if uploaded_file is not None:
            fname, raw_bytes = uploaded_file
            txt, imgs = parse_document_bytes(fname, raw_bytes)
            temp_images.extend(imgs)
            analyzed_sources.append(f"직접 업로드 문서: {fname}")
            if existing_body:
                sections.append(f"\n[웹 공고 요약 본문]\n{existing_body[:4000]}")
            if txt:
                sections.append(f"\n[업로드 첨부파일 전문: {fname}]\n{txt[:28000]}")
            elif imgs:
                sections.append(f"\n[업로드 파일: {fname}] (이미지/스캔 문서 — 첨부된 이미지를 직접 읽어 분석하세요)")
            attachments_meta.append({"name": fname, "url": "", "parsed": True, "uploaded": True})
        else:
            fetched = fetch_and_extract_contest_docs(detail_url, max_docs=2, include_poster=True)
            attachments_meta = fetched.get("attachments", [])
            temp_images.extend(fetched.get("temp_images", []))

            page_text = fetched.get("page_text") or existing_body
            if page_text:
                analyzed_sources.append("웹 상세 페이지 본문")
                sections.append(f"\n[웹 상세 페이지 본문]\n{page_text[:10000]}")

            for doc in fetched.get("extracted_docs", []):
                analyzed_sources.append(f"첨부파일: {doc['name']}")
                sections.append(f"\n[첨부파일 전문: {doc['name']}]\n{doc['text'][:24000]}")

            if temp_images:
                analyzed_sources.append(f"포스터/이미지 {len(temp_images)}장 (멀티모달 분석)")

            skipped = fetched.get("skipped_by_robots") or []
            if skipped:
                sections.append(f"\n[참고: robots.txt 정책으로 자동 다운로드를 건너뛴 첨부파일: {', '.join(skipped)}]")

        user_prompt = "\n".join(sections)[:48000]

        parsed, meta = client.complete_json(
            system_prompt=DEEP_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            task_type="deep_analyze",
            items_count=1,
            attach_files=temp_images[:2] if temp_images else None,
            timeout_sec=150,
        )

        if not isinstance(parsed, dict):
            raise ValueError("DeepSeek deep analyzer did not return a JSON object.")

        parsed["analyzed_sources"] = analyzed_sources
        return parsed, attachments_meta, meta
    finally:
        _cleanup_files(temp_images)
