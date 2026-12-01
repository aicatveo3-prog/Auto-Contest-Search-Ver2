from __future__ import annotations

import json
import socket
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

import requests

from backend.config import (
    KAKAO_CLIENT_SECRET,
    KAKAO_REDIRECT_URI,
    KAKAO_REST_API_KEY,
    KAKAO_TOKENS_PATH,
)
from kakao import KAKAO_TOKEN_URL, save_tokens, send_kakao_text

HOST_PORT = 5050


class DualStackHTTPServer(ThreadingHTTPServer):
    """IPv4 + IPv6 dual-stack server on localhost:5050 (handles both 127.0.0.1 and ::1)."""

    address_family = socket.AF_INET6
    allow_reuse_address = True

    def server_bind(self) -> None:
        # Allow both IPv6 (::1) and IPv4-mapped (127.0.0.1) connections on Windows
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def _create_callback_server(port: int, handler_cls: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    try:
        return DualStackHTTPServer(("::", port), handler_cls)
    except OSError:
        # Fallback to IPv4-only if IPv6 stack is disabled on host
        return ThreadingHTTPServer(("127.0.0.1", port), handler_cls)


def exchange_code_for_tokens(code: str) -> Dict[str, Any]:
    payload = {
        "grant_type": "authorization_code",
        "client_id": KAKAO_REST_API_KEY,
        "redirect_uri": KAKAO_REDIRECT_URI,
        "code": code,
    }
    if KAKAO_CLIENT_SECRET:
        payload["client_secret"] = KAKAO_CLIENT_SECRET

    resp = requests.post(KAKAO_TOKEN_URL, data=payload, timeout=15)
    if resp.status_code != 200:
        raise RuntimeError(f"토큰 발급 실패 (HTTP {resp.status_code}): {resp.text}")
    data = resp.json()
    now_ts = int(time.time())
    tokens = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "token_type": data.get("token_type", "bearer"),
        "scope": data.get("scope", "talk_message"),
        "expires_at": now_ts + int(data.get("expires_in", 21599)),
        "refresh_token_expires_at": now_ts + int(data.get("refresh_token_expires_in", 5183999)),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    return tokens


def main() -> None:
    if not KAKAO_REST_API_KEY:
        print("=" * 64)
        print("[오류] .env 파일에 KAKAO_REST_API_KEY가 비어 있습니다.")
        print()
        print("1. https://developers.kakao.com/ 접속 후 애플리케이션 생성")
        print("2. [앱 키] -> REST API 키를 복사해 .env의 KAKAO_REST_API_KEY= 에 입력")
        print("3. [카카오 로그인] 활성화 ON -> Redirect URI에 아래 주소 등록:")
        print(f"   {KAKAO_REDIRECT_URI}")
        print("4. [카카오 로그인 > 동의항목] -> '카카오톡 메시지 전송(talk_message)' 동의 ON")
        print("5. [앱 설정 > 플랫폼 > Web] -> 사이트 도메인에 SITE_PUBLIC_URL 등록")
        print("=" * 64)
        return

    parsed_uri = urllib.parse.urlparse(KAKAO_REDIRECT_URI)
    port = parsed_uri.port or HOST_PORT
    callback_path = parsed_uri.path or "/callback"

    result: Dict[str, Optional[str]] = {"code": None, "error": None}
    done_event = threading.Event()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != callback_path:
                self.send_response(404)
                self.end_headers()
                return

            qs = urllib.parse.parse_qs(parsed.query)
            if "error" in qs:
                result["error"] = qs.get("error_description", qs["error"])[0]
                body = f"<h2>카카오 인증 실패</h2><p>{result['error']}</p>"
            elif "code" in qs:
                result["code"] = qs["code"][0]
                body = (
                    "<html><meta charset='utf-8'><body style='font-family:sans-serif;padding:40px;text-align:center;'>"
                    "<h2>공모전 레이더 카카오톡 인증 완료!</h2>"
                    "<p>토큰을 저장했습니다. 이 창을 닫고 터미널을 확인해 주세요.</p>"
                    "</body></html>"
                )
            else:
                result["error"] = "인가 코드(code)가 전달되지 않았습니다."
                body = "<h2>인가 코드를 받지 못했습니다.</h2>"

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            done_event.set()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = _create_callback_server(port, CallbackHandler)
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    auth_params = urllib.parse.urlencode(
        {
            "client_id": KAKAO_REST_API_KEY,
            "redirect_uri": KAKAO_REDIRECT_URI,
            "response_type": "code",
            "scope": "talk_message",
        }
    )
    auth_url = f"https://kauth.kakao.com/oauth/authorize?{auth_params}"

    print("=" * 64)
    print(f"[공모전 레이더] 카카오 OAuth 로컬 서버 시작 (localhost:{port}, IPv4/IPv6 듀얼스택)")
    print("브라우저에서 카카오 로그인 및 '카카오톡 메시지 전송' 동의를 완료해 주세요.")
    print(f"\n인증 URL (자동으로 안 열리면 복사해 접속):\n{auth_url}\n")
    print("=" * 64)

    try:
        webbrowser.open(auth_url)
    except Exception:
        pass

    got_it = done_event.wait(timeout=300)
    server.shutdown()
    server.server_close()

    if not got_it:
        print("[시간 초과] 5분 안에 인증이 완료되지 않았습니다. 다시 실행해 주세요.")
        return

    if result["error"]:
        print(f"[인증 오류] {result['error']}")
        return

    assert result["code"] is not None
    print("인가 코드 수신 완료! access_token / refresh_token 발급 중...")
    tokens = exchange_code_for_tokens(result["code"])
    save_tokens(tokens)
    print(f"[성공] 토큰 저장 완료 -> {KAKAO_TOKENS_PATH}")

    try:
        send_kakao_text(
            text="[공모전 레이더] 카카오톡 '나에게 보내기' 최초 연동이 완료되었습니다!\n매일 오전 8시에 신규 공모전 알림을 보내드릴게요.",
            button_title="공모전 레이더 보기",
            access_token=tokens["access_token"],
        )
        print("[테스트 발송 성공] 카카오톡 '나와의 채팅'을 확인해 보세요!")
    except Exception as exc:
        print(f"[안내] 토큰은 저장되었지만 테스트 발송 중 오류가 발생했습니다: {exc}")
        print("Kakao Developers > 플랫폼 > Web 도메인에 SITE_PUBLIC_URL이 등록되었는지 확인해 주세요.")


if __name__ == "__main__":
    main()
