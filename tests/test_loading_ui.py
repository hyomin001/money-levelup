# -*- coding: utf-8 -*-
"""전역 로딩 UI(오버레이) 테스트.

핵심 계약:
  · 버튼/탭/메뉴/폼 제출 같은 상호작용에만 반응하고, 입력창 클릭·타이핑에는 반응하지 않는다.
  · 120~150ms 안에 끝나는 초단기 갱신은 깜빡임 방지를 위해 넘긴다.
  · 실행이 끝나면 즉시 해제되고, 15초 안전 타임아웃이 있다.
  · CSS 는 markdown(unsafe_allow_html)으로, JS 는 components.html(iframe)로 들어가
    HTML/JS 코드가 화면에 글자로 노출되지 않는다.
"""
from streamlit.testing.v1 import AppTest

from utils import loading_ui as L
from utils.core import default_user


def test_timing_contract():
    assert 120 <= L.SHOW_DELAY_MS <= 150
    assert L.SAFETY_TIMEOUT_MS == 15_000
    assert L.LONG_RUN_DELAY_MS >= L.SHOW_DELAY_MS


def test_css_has_overlay_spinner_and_fallback():
    css = L.loading_css()
    assert css.startswith("<style>") and css.rstrip().endswith("</style>")
    assert L.LOADING_MARKER in css
    assert "hml-loading-spin" in css
    assert "position: fixed" in css
    assert L.LOADING_TEXT in css
    assert "html:not(.hml-js)" in css
    assert "data-test-script-state" in css


def test_script_watches_streamlit_run_state():
    js = L.loading_script()
    assert "window.parent" in js
    assert "data-test-script-state" in js
    assert "stStatusWidget" in js
    assert "MutationObserver" in js
    assert "setInterval" in js
    assert L.LOADING_MARKER in js
    assert L.LOADING_TEXT in js


def test_script_ignores_typing_but_catches_clicks():
    js = L.loading_script()
    assert "isTextEntry" in js
    assert "TEXTAREA" in js
    assert "pointerdown" in js
    assert "stFormSubmitButton" in js
    assert '[role="tab"]' in js


def test_script_has_timers_and_immediate_release():
    js = L.loading_script()
    assert "SHOW_DELAY = 140" in js
    assert "SAFETY_MS = 15000" in js
    assert "hideOverlay" in js


def _app(with_user=True):
    at = AppTest.from_file("app.py", default_timeout=90)
    if with_user:
        u = default_user(1_000_000, 500_000)
        u["guide_seen"] = True
        at.session_state["profile"] = {"name": "테스터", "birth_year": 2000, "uid": "pytest_2000"}
        at.session_state["user"] = u
    at.run()
    return at


def test_injection_keeps_css_in_markdown_and_js_in_iframe():
    at = _app(with_user=True)
    assert not at.exception, [str(e.value) for e in at.exception]

    markdowns = [m.value or "" for m in at.markdown]
    srcdocs = [getattr(e.proto, "srcdoc", "") for e in at.get("iframe")]

    assert any(L.LOADING_MARKER in s and "<script>" in s for s in srcdocs)
    assert any("<style>" in m and L.LOADING_MARKER in m for m in markdowns)
    # 로딩 JS 가 markdown 으로 들어가면 코드가 화면에 글자로 노출된다 → 금지
    assert not any(L.LOADING_MARKER in m and "<script" in m for m in markdowns)


def test_overlay_is_injected_on_landing_too():
    at = _app(with_user=False)
    assert not at.exception, [str(e.value) for e in at.exception]
    srcdocs = [getattr(e.proto, "srcdoc", "") for e in at.get("iframe")]
    assert any(L.LOADING_MARKER in s for s in srcdocs)
