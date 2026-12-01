from __future__ import annotations

import argparse
import json

from backend.worker.ai_policy_analyzer import analyze_ai_policy_batch
from backend.worker.pipeline import run_collection_pipeline, run_deep_analysis_batch


def main() -> None:
    parser = argparse.ArgumentParser(description="공모전 자동 수집 & DeepSeek V4.1 정규화/심층문서분석 실행기")
    parser.add_argument("--sources", nargs="*", help="수집할 source_id 목록 (생략 시 전체)")
    parser.add_argument("--max-items", type=int, default=45, help="사이트별 최대 수집 건수")
    parser.add_argument("--batch-size", type=int, default=10, help="DeepSeek 호출당 배치 건수")
    parser.add_argument("--workers", type=int, default=3, help="LLM 병렬 워커 수")
    parser.add_argument("--model", type=str, default=None, help="사용할 OpenCode 모델 (예: opencode-go/gemini-4-argon, opencode-go/deepseek-v4.1-flash)")
    parser.add_argument("--since-days", type=int, default=95, help="최근 N일 이내 공고만 유지 (0이면 제한 없음)")
    parser.add_argument("--no-details", action="store_true", help="상세 페이지 본문 수집 생략")
    parser.add_argument("--no-llm", action="store_true", help="1차 웹 수집만 수행 (DeepSeek 생략)")
    parser.add_argument("--llm-only", action="store_true", help="웹 수집 없이 대기열(pending)만 DeepSeek 처리")
    parser.add_argument("--retry-errors", action="store_true", help="오류(error) 상태 공고를 다시 pending으로 재시도")
    parser.add_argument("--deep-all", action="store_true", help="미분석 공고의 첨부파일·포스터 심층 분석까지 실행")
    parser.add_argument("--deep-only", action="store_true", help="수집 없이 미분석 공고 심층 문서 분석만 실행")
    parser.add_argument("--deep-limit", type=int, default=30, help="심층 문서 분석 최대 건수")
    parser.add_argument("--analyze-ai-policy", action="store_true", help="기존 공고들의 AI 필수/허용/금지 규정을 DeepSeek로 전수 분석")
    parser.add_argument("--recheck-ai-policy", action="store_true", help="이미 분석된 공고도 포함해 AI 정책 재분석")
    args = parser.parse_args()

    out = {}
    if args.analyze_ai_policy or args.recheck_ai_policy:
        out["ai_policy"] = analyze_ai_policy_batch(
            only_unanalyzed=not args.recheck_ai_policy,
            fetch_missing_pages=True,
            batch_size=8,
        )
    else:
        if not args.deep_only:
            out["collect"] = run_collection_pipeline(
                source_ids=args.sources,
                max_items_per_source=args.max_items,
                fetch_details=not args.no_details,
                process_with_llm=not args.no_llm,
                batch_size=args.batch_size,
                skip_fetch=args.llm_only,
                retry_errors=args.retry_errors,
                llm_workers=args.workers,
                since_days=args.since_days if args.since_days > 0 else None,
                model_override=args.model,
            )
        if args.deep_all or args.deep_only:
            out["deep_analysis"] = run_deep_analysis_batch(
                limit=args.deep_limit,
                workers=args.workers,
                model_override=args.model,
            )

    print(json.dumps(out if len(out) > 1 else next(iter(out.values())), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
