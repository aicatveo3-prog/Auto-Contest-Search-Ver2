from __future__ import annotations

from pathlib import Path
from typing import Optional

from backend.config import BASE_DIR
from backend.database import get_conn, utcnow_iso
from backend.worker.llm_client import OpenCodeDeepSeekClient


def record_and_diagnose_failure(
    source_id: str,
    error_msg: str,
    sample_html: str = "",
    run_ai_diagnosis: bool = True,
) -> Optional[str]:
    """
    Safe-mode Self-Healer:
    Records collector failure in heal_events and asks DeepSeek V4.1 via OpenCode Go
    to diagnose the selector/HTML change and suggest a fix (does NOT auto-overwrite code).
    """
    diagnosis = ""
    status = "pending"

    if run_ai_diagnosis:
        collector_file = BASE_DIR / "backend" / "collectors" / f"{source_id}.py"
        code_snippet = collector_file.read_text(encoding="utf-8")[:2500] if collector_file.exists() else ""
        client = OpenCodeDeepSeekClient()
        try:
            res, _ = client.complete_json(
                system_prompt=(
                    "You are a Python web collector self-healing diagnostician. "
                    "Analyze the collector code, error message, and HTML snippet. "
                    "Return ONLY JSON: {\"root_cause\": \"...\", \"suggested_fix\": \"...\", \"selector_hint\": \"...\"}"
                ),
                user_prompt=(
                    f"source_id: {source_id}\n"
                    f"error: {error_msg}\n\n"
                    f"[COLLECTOR CODE]\n{code_snippet}\n\n"
                    f"[HTML SAMPLE]\n{sample_html[:2000]}"
                ),
                task_type="heal",
                items_count=1,
                timeout_sec=90,
            )
            diagnosis = str(res)
            status = "diagnosed"
        except Exception as exc:
            diagnosis = f"Auto-diagnosis failed: {exc}"
            status = "failed"

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO heal_events (created_at, source_id, trigger_error, diagnosis, status) VALUES (?, ?, ?, ?, ?)",
            (utcnow_iso(), source_id, error_msg[:500], diagnosis[:3000], status),
        )
    return diagnosis
