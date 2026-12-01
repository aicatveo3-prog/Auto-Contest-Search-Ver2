from __future__ import annotations

import hashlib
from typing import List, Optional
from pydantic import BaseModel, Field


class RawContestItem(BaseModel):
    source_id: str
    source_name: str
    external_id: str
    raw_title: str
    detail_url: str
    organizer_hint: str = ""
    period_hint: str = ""
    category_hint: str = ""
    raw_body: str = ""
    poster_urls: List[str] = Field(default_factory=list)

    def content_hash(self) -> str:
        payload = "|".join([
            self.source_id,
            self.external_id,
            self.raw_title.strip(),
            self.period_hint.strip(),
            self.raw_body[:1200].strip(),
        ])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


class NormalizedContest(BaseModel):
    item_key: str = ""
    is_valid_contest: bool = True
    rejection_reason: str = ""
    title: str
    organizer: str = "미상"
    categories: List[str] = Field(default_factory=list)
    target_audience: List[str] = Field(default_factory=list)
    start_date: Optional[str] = None
    deadline_date: Optional[str] = None
    is_rolling: bool = False
    prize_total_krw: Optional[int] = None
    prize_summary: str = ""
    summary_3lines: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)
    apply_url: str = ""
    confidence_score: float = 0.8
    ai_policy: str = "unspecified"  # required | allowed | prohibited | unspecified
    ai_policy_note: str = ""
    prize_breakdown: List[dict] = Field(default_factory=list)
    eligibility_detail: str = ""
    deliverable_detail: str = ""
