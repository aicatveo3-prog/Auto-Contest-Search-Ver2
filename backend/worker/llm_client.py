from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from backend.config import (
    DATA_DIR,
    MAX_DAILY_TOKENS,
    OPENCODE_API_KEY,
    OPENCODE_API_MODEL,
    OPENCODE_BASE_URL,
    OPENCODE_MODEL,
)
from backend.database import get_today_token_usage, log_llm_usage


class BudgetExceededError(RuntimeError):
    pass


def _extract_json_block(text: str) -> Any:
    text = text.strip()
    # Try direct parse first
    try:
        return json.loads(text)
    except Exception:
        pass

    # Strip ```json ... ``` fences
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except Exception:
            pass

    # Find outermost [ ... ] or { ... }
    for open_ch, close_ch in [("[", "]"), ("{", "}")]:
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except Exception:
                pass
    raise ValueError(f"Could not parse JSON from DeepSeek output: {text[:400]}")


class OpenCodeDeepSeekClient:
    """
    Unified client for OpenCode Go + DeepSeek V4.1 Flash.
    - If OPENCODE_API_KEY is configured in .env -> uses OpenAI-compatible HTTP API (fastest).
    - Otherwise -> automatically uses the local authenticated `opencode` CLI (`opencode-go/deepseek-v4.1-flash`).
    """

    def __init__(self, model_override: Optional[str] = None) -> None:
        self.api_key = OPENCODE_API_KEY
        self.base_url = OPENCODE_BASE_URL
        self.cli_model = (model_override or OPENCODE_MODEL).strip()
        self.api_model = (model_override.split("/")[-1] if model_override else OPENCODE_API_MODEL).strip()
        self.opencode_exe = shutil.which("opencode")
        self._use_api = bool(self.api_key)

    @property
    def active_mode(self) -> str:
        return "api" if self._use_api else "cli"

    def check_budget(self) -> None:
        used = get_today_token_usage()
        if used >= MAX_DAILY_TOKENS:
            raise BudgetExceededError(
                f"Daily token budget reached ({used:,} / {MAX_DAILY_TOKENS:,}). "
                "Waiting for next window to protect OpenCode Go rolling cap."
            )

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        task_type: str = "extract",
        items_count: int = 1,
        attach_files: Optional[List[str]] = None,
        timeout_sec: int = 90,
    ) -> Tuple[Any, Dict[str, Any]]:
        self.check_budget()
        t0 = time.perf_counter()

        try:
            if self._use_api and not attach_files:
                raw_text, meta = self._call_api(system_prompt, user_prompt)
                mode = "api"
                model_name = self.api_model
            else:
                raw_text, meta = self._call_cli(
                    system_prompt, user_prompt, attach_files=attach_files, timeout_sec=timeout_sec
                )
                mode = "cli"
                model_name = self.cli_model

            parsed = _extract_json_block(raw_text)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            log_llm_usage(
                mode=mode,
                model=model_name,
                task_type=task_type,
                items_count=items_count,
                input_tokens=meta.get("input_tokens", 0),
                output_tokens=meta.get("output_tokens", 0),
                latency_ms=latency_ms,
                success=True,
            )
            meta["latency_ms"] = latency_ms
            meta["mode"] = mode
            return parsed, meta

        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            log_llm_usage(
                mode=self.active_mode,
                model=self.api_model if self.active_mode == "api" else self.cli_model,
                task_type=task_type,
                items_count=items_count,
                input_tokens=0,
                output_tokens=0,
                latency_ms=latency_ms,
                success=False,
                error_msg=str(exc),
            )
            raise

    def _call_api(self, system_prompt: str, user_prompt: str) -> Tuple[str, Dict[str, Any]]:
        url = self.base_url.rstrip("/") + "/chat/completions"
        resp = httpx.post(
            url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.api_model,
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=90.0,
        )
        resp.raise_for_status()
        data = resp.json()
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        usage = data.get("usage") or {}
        meta = {
            "input_tokens": int(usage.get("prompt_tokens", 0)),
            "output_tokens": int(usage.get("completion_tokens", 0)),
            "cost": 0.0,
        }
        return content, meta

    def _call_cli(
        self,
        system_prompt: str,
        user_prompt: str,
        attach_files: Optional[List[str]] = None,
        timeout_sec: int = 90,
    ) -> Tuple[str, Dict[str, Any]]:
        if not self.opencode_exe:
            raise RuntimeError("`opencode` CLI not found in PATH and OPENCODE_API_KEY is not set.")

        # Put large payload into a temp file attached via --file so we never hit Windows 8KB CLI limit
        # and avoid any interactive stdin quirks.
        tmp_path: Optional[Path] = None
        try:
            tmp_dir = DATA_DIR / "_tmp_llm"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".txt", prefix="contest_task_", dir=str(tmp_dir), delete=False, encoding="utf-8"
            ) as tf:
                tf.write(f"=== 작업 요청 및 출력 스키마 ===\n{system_prompt.strip()}\n\n=== 분석할 공모전 데이터 ===\n{user_prompt}\n")
                tmp_path = Path(tf.name)

            cmd = [
                self.opencode_exe,
                "run",
                "--pure",
                "-m",
                self.cli_model,
                "--format",
                "json",
                "-f",
                str(tmp_path),
            ]
            for fpath in attach_files or []:
                if os.path.exists(fpath):
                    cmd.extend(["-f", fpath])

            cmd.extend([
                "--",
                "첨부된 텍스트 파일의 작업 요청과 공모전 데이터를 읽고, 도구를 호출하지 말고 요청된 출력 스키마에 맞는 유효한 JSON만 바로 출력하세요.",
            ])

            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0:
                raise RuntimeError(f"opencode run failed (rc={proc.returncode}): {proc.stderr[:400]}")

            text_parts: List[str] = []
            in_tok = 0
            out_tok = 0
            cost = 0.0
            for line in proc.stdout.splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                etype = ev.get("type")
                part = ev.get("part") or {}
                if etype == "text" and part.get("text"):
                    text_parts.append(part["text"])
                elif etype == "step_finish":
                    toks = part.get("tokens") or {}
                    in_tok += int(toks.get("input", 0))
                    out_tok += int(toks.get("output", 0))
                    cost += float(part.get("cost", 0.0) or 0.0)

            full_text = "".join(text_parts).strip()
            if not full_text:
                raise RuntimeError(f"Empty text from opencode CLI. stdout={proc.stdout[:400]}")

            return full_text, {"input_tokens": in_tok, "output_tokens": out_tok, "cost": cost}
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
