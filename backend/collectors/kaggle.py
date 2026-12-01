from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Tuple

from backend.collectors.base import BaseCollector
from backend.config import KAGGLE_KEY, KAGGLE_USERNAME
from backend.models import RawContestItem


class KaggleCollector(BaseCollector):
    source_id = "kaggle"
    source_name = "캐글 (Kaggle)"
    category_hint = "AI/IT"
    API_URL = "https://www.kaggle.com/api/v1/competitions/list"

    def _get_credentials(self) -> Tuple[str, str]:
        if KAGGLE_USERNAME and KAGGLE_KEY:
            return KAGGLE_USERNAME, KAGGLE_KEY
        kaggle_json = Path(os.path.expanduser("~/.kaggle/kaggle.json"))
        if kaggle_json.exists():
            try:
                data = json.loads(kaggle_json.read_text(encoding="utf-8"))
                return str(data.get("username") or ""), str(data.get("key") or "")
            except Exception:
                pass
        return "", ""

    def collect(self, max_items: int = 15, fetch_details: bool = True) -> List[RawContestItem]:
        user, key = self._get_credentials()
        if not user or not key:
            raise RuntimeError(
                "Kaggle 공식 API 인증 필요: kaggle.com/settings 에서 API Token 발급 후 "
                ".env에 KAGGLE_USERNAME / KAGGLE_KEY 또는 ~/.kaggle/kaggle.json 을 설정하세요."
            )

        resp = self.session.get(
            self.API_URL,
            params={"sortBy": "latestDeadline", "page": 1},
            auth=(user, key),
            timeout=15,
        )
        resp.raise_for_status()
        rows = resp.json()
        if not isinstance(rows, list):
            return []

        items: List[RawContestItem] = []
        for row in rows:
            ref = str(row.get("ref") or "").strip()
            title = str(row.get("title") or "").strip()
            if not ref or not title:
                continue
            detail_url = ref if ref.startswith("http") else f"https://www.kaggle.com/competitions/{ref}"
            slug = ref.rstrip("/").split("/")[-1]
            deadline = str(row.get("deadline") or "")[:10]
            reward = str(row.get("reward") or "")
            org = str(row.get("organizationName") or "Kaggle").strip()
            desc = str(row.get("description") or "")
            tags = [t.get("name", "") for t in (row.get("tags") or []) if isinstance(t, dict)]
            body = "\n".join(filter(None, [
                f"Competition: {title}",
                f"Organization: {org}",
                f"Category: {row.get('category', '')}",
                f"Reward: {reward}",
                f"Deadline: {deadline}",
                f"Teams: {row.get('teamCount', 0)}",
                f"Tags: {', '.join(tags)}" if tags else "",
                f"Description: {desc}",
            ]))
            items.append(
                RawContestItem(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    external_id=slug,
                    raw_title=title,
                    detail_url=detail_url,
                    organizer_hint=org,
                    period_hint=deadline,
                    category_hint=self.category_hint,
                    raw_body=body[:3500],
                )
            )
            if len(items) >= max_items:
                break
        return items
