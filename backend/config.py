from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "contests.db"

OPENCODE_API_KEY = os.getenv("OPENCODE_API_KEY", "").strip()
OPENCODE_BASE_URL = os.getenv("OPENCODE_BASE_URL", "https://opencode.ai/zen/go/v1").strip()
OPENCODE_MODEL = os.getenv("OPENCODE_MODEL", "opencode-go/deepseek-v4.1-flash").strip()
OPENCODE_API_MODEL = os.getenv("OPENCODE_API_MODEL", "deepseek-v4.1-flash").strip()

DATA_GO_KR_API_KEY = os.getenv("DATA_GO_KR_API_KEY", "").strip()
BIZINFO_API_KEY = os.getenv("BIZINFO_API_KEY", "").strip()
KAGGLE_USERNAME = os.getenv("KAGGLE_USERNAME", "").strip()
KAGGLE_KEY = os.getenv("KAGGLE_KEY", "").strip()

MAX_LLM_CALLS_PER_RUN = int(os.getenv("MAX_LLM_CALLS_PER_RUN", "200"))
MAX_DAILY_TOKENS = int(os.getenv("MAX_DAILY_TOKENS", "5000000"))
BATCH_SIZE_PER_CALL = int(os.getenv("BATCH_SIZE_PER_CALL", "5"))

# KakaoTalk 'Send to Me' & GitHub Pages deployment
KAKAO_REST_API_KEY = os.getenv("KAKAO_REST_API_KEY", "").strip()
KAKAO_CLIENT_SECRET = os.getenv("KAKAO_CLIENT_SECRET", "").strip()
KAKAO_REDIRECT_URI = os.getenv("KAKAO_REDIRECT_URI", "http://localhost:5050/callback").strip()
KAKAO_TOKENS_PATH = BASE_DIR / os.getenv("KAKAO_TOKENS_PATH", "kakao_tokens.json").strip()
SITE_PUBLIC_URL = os.getenv("SITE_PUBLIC_URL", "http://127.0.0.1:8000").strip()
AUTO_GIT_PUSH = os.getenv("AUTO_GIT_PUSH", "true").strip().lower() in ("1", "true", "yes", "on")
KAKAO_AI_POLICY_FILTER = os.getenv("KAKAO_AI_POLICY_FILTER", "required").strip().lower()  # required | usable | all

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}
