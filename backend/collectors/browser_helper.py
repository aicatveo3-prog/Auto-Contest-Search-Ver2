from __future__ import annotations

from typing import Optional

from playwright.sync_api import sync_playwright

from backend.config import HTTP_HEADERS


def render_page_html(
    url: str,
    wait_selector: Optional[str] = None,
    wait_ms: int = 3200,
    scroll: bool = True,
    timeout_ms: int = 25000,
) -> str:
    """Renders a client-side JS/SPA page cleanly using headless Chromium via Playwright."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                user_agent=HTTP_HEADERS["User-Agent"],
                locale="ko-KR",
                viewport={"width": 1366, "height": 900},
            )
            page = context.new_page()
            # Block heavy video/font assets for speed
            page.route(
                "**/*.{woff,woff2,ttf,mp4,webm}",
                lambda route: route.abort(),
            )
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            if wait_selector:
                try:
                    page.wait_for_selector(wait_selector, timeout=6000)
                except Exception:
                    pass
            if wait_ms > 0:
                page.wait_for_timeout(wait_ms)
            if scroll:
                try:
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.4)")
                    page.wait_for_timeout(800)
                except Exception:
                    pass
            return page.content()
        finally:
            browser.close()
