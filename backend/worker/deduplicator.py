from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher
from typing import Optional

from backend.database import get_conn


def normalize_title(title: str) -> str:
    t = title.lower()
    t = re.sub(r"\[[^\]]*\]|【[^】]*】|\([^)]*\)|「|」|〈|〉", " ", t)
    t = re.sub(r"202\d년?|제\s*\d+\s*회|제\s*\d+\s*차", " ", t)
    t = re.sub(r"[^가-힣a-z0-9]", "", t)
    return t


def find_or_make_canonical_key(title: str, organizer: str, deadline_date: Optional[str]) -> str:
    norm_t = normalize_title(title)
    if len(norm_t) >= 6:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT canonical_key, title, deadline_date FROM contests ORDER BY id DESC LIMIT 300"
            ).fetchall()
            for row in rows:
                other_t = normalize_title(row["title"])
                if not other_t:
                    continue
                ratio = SequenceMatcher(None, norm_t, other_t).ratio()
                same_deadline = (not deadline_date) or (not row["deadline_date"]) or (deadline_date == row["deadline_date"])
                if ratio >= 0.84 and same_deadline:
                    return row["canonical_key"]

    base = f"{norm_t or title.strip().lower()}|{deadline_date or 'nodate'}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:20]
