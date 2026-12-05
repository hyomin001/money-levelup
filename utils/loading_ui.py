# -*- coding: utf-8 -*-
"""전역 로딩 UI — 어디를 들어가거나 버튼을 눌러도 "기다리면 되구나"가 보이게 한다.

동작 방식
  · 화면 전체를 덮는 반투명 오버레이 + 도는 스피너 + 짧은 문구를 띄운다.
  · 버튼·탭·메뉴·폼 제출처럼 서버를 다시 부르는 상호작용에만 반응한다.
    (입력창 클릭·타이핑은 건드리지 않는다)
  · 서버 실행이 140ms 안에 끝나는 초단기 갱신은 깜빡임 방지를 위해 그냥 넘긴다.
  · 실행이 끝나면 즉시 사라지고, 혹시 신호를 놓쳐도 15초 뒤에는 무조건 풀린다.

구현 메모
  · CSS 는 st.markdown(unsafe_allow_html=True)으로, JS 는 components.html(iframe, height=0)로
    넣는다. Streamlit 은 markdown 안의 <script> 를 실행하지 않으므로 이 구분을 지켜야
    코드가 화면에 글자로 노출되지 않는다.
  · JS 는 같은 출처인 부모 문서(document)에 오버레이를 직접 붙인다.
    부모 접근이 막힌 환경에서는 CSS 폴백(html:not(.hml-js) 규칙)이 대신 동작한다.
"""

import json

import streamlit as st
import streamlit.components.v1 as components

# ── 설정값 ────────────────────────────────────────────────────────────────
LOADING_MARKER = "hml-loading-overlay"
LOADING_TEXT = "잠시만요, 처리 중이에요..."
DEFAULT_ACCENT = "#3182F6"

SHOW_DELAY_MS = 140        # 클릭 직후 실행 — 이보다 짧으면 깜빡임 방지로 생략
LONG_RUN_DELAY_MS = 2500      # 클릭 없이 도는 서버 작업(첫 로딩·자동 갱신)
SAFETY_TIMEOUT_MS = 15000     # 안전 타임아웃(ms)

_CSS_TEMPLATE = """
#hml-loading-overlay {
  position: fixed !important;
  inset: 0 !important;
  z-index: 2147483000 !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  background: rgba(8, 10, 14, 0.55) !important;
  -webkit-backdrop-filter: blur(2px);
  backdrop-filter: blur(2px);
  opacity: 0;
  visibility: hidden;
  pointer-events: none;
  transition: opacity 140ms ease, visibility 140ms ease;
}
#hml-loading-overlay.hml-show {
  opacity: 1;
  visibility: visible;
  pointer-events: auto;
}
#hml-loading-overlay .hml-loading-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  min-width: 190px;
  padding: 22px 26px;
  border-radius: 16px;
  background: rgba(20, 24, 34, 0.94);
  border: 1px solid rgba(255, 255, 255, 0.14);
  box-shadow: 0 14px 44px rgba(0, 0, 0, 0.5);
}
#hml-loading-overlay .hml-loading-spinner {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 3px solid rgba(255, 255, 255, 0.16);
  border-top-color: __ACCENT__;
  animation: hml-loading-spin 0.9s linear infinite;
}
#hml-loading-overlay .hml-loading-text {
  font-family: 'Noto Sans KR', -apple-system, BlinkMacSystemFont, 'Apple SD Gothic Neo', sans-serif;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.2px;
  color: #F5F7FA;
  white-space: nowrap;
}
@keyframes hml-loading-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  #hml-loading-overlay .hml-loading-spinner { animation-duration: 2.4s; }
}

/* JS 가 부모 문서에 붙지 못한 환경(부모 접근 차단)을 위한 CSS 폴백.
   JS 가 정상 설치되면 html 에 hml-js 클래스가 붙어 이 규칙은 꺼진다. */
html:not(.hml-js) [data-testid="stApp"][data-test-script-state="running"]::after {
  content: "__TEXT__";
  position: fixed;
  inset: 0;
  z-index: 2147483000;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: 'Noto Sans KR', -apple-system, sans-serif;
  font-size: 14px;
  font-weight: 600;
  color: #F5F7FA;
  background: rgba(8, 10, 14, 0.55);
  pointer-events: none;
  opacity: 0;
  animation: hml-loading-fallback 120ms ease __SHOW__ms forwards;
}
@keyframes hml-loading-fallback {
  to { opacity: 1; }
}
"""

_SCRIPT_TEMPLATE = """
<script>
(function () {
  var parentWin = window.parent;
  var doc;
  try {
    doc = parentWin.document;
  } catch (e) {
    return;  // 부모 접근 불가 — CSS 폴백이 처리한다.
  }
  if (!doc || !doc.body) return;
  if (doc.getElementById("@@MARKER@@") && parentWin.__hmlLoadingInstalled) return;  // 이미 설치됨
  parentWin.__hmlLoadingInstalled = true;

  var SHOW_DELAY = __SHOW__;        // 이보다 짧게 끝나는 갱신은 넘긴다
  var LONG_RUN_DELAY = __LONG__;      // 클릭 없이 도는 서버 작업
  var SAFETY_MS = __SAFETY__;     // 안전 타임아웃
  var CLICK_WINDOW = 2000;       // 클릭 후 이 시간 안에 시작된 실행만 '클릭 때문'으로 본다

  var head = doc.head || doc.documentElement;
  if (!doc.getElementById("hml-loading-style")) {
    var styleEl = doc.createElement("style");
    styleEl.id = "hml-loading-style";
    styleEl.appendChild(doc.createTextNode(__CSS_JSON__));
    head.appendChild(styleEl);
  }

  var overlay = doc.getElementById("@@MARKER@@");
  if (!overlay) {
    overlay = doc.createElement("div");
    overlay.id = "@@MARKER@@";
    overlay.setAttribute("role", "status");
    overlay.setAttribute("aria-live", "polite");
    overlay.setAttribute("aria-busy", "true");
    overlay.innerHTML = '<div class="hml-loading-box"><div class="hml-loading-spinner"></div>'
      + '<div class="hml-loading-text">__TEXT__</div></div>';
    doc.body.appendChild(overlay);
  }
  doc.documentElement.classList.add("hml-js");

  var shown = false, showTimer = null, safetyTimer = null, lastInteract = 0, running = false;

  function appEl() {
    return doc.querySelector('[data-testid="stApp"]') || doc.querySelector('.stApp');
  }

  function statusWidgetVisible() {
    var el = doc.querySelector('[data-testid="stStatusWidget"]');
    if (!el) return false;
    var cs = null;
    try { cs = parentWin.getComputedStyle(el); } catch (e) { cs = null; }
    if (cs) {
      if (cs.display === "none" || cs.visibility === "hidden") return false;
      if (parseFloat(cs.opacity || "1") === 0) return false;
    }
    var rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function isRunning() {
    var app = appEl();
    if (app) {
      var state = app.getAttribute("data-test-script-state");
      if (state === "running" || state === "stopping") return true;
      if (state === "initial") return statusWidgetVisible();
      if (state === "notRunning") return false;
    }
    return statusWidgetVisible();
  }

  function showOverlay() {
    if (shown) return;
    shown = true;
    overlay.classList.add("hml-show");
    clearTimeout(safetyTimer);
    safetyTimer = setTimeout(hideOverlay, SAFETY_MS);
  }

  function hideOverlay() {
    clearTimeout(showTimer);
    showTimer = null;
    clearTimeout(safetyTimer);
    safetyTimer = null;
    if (!shown) {
      overlay.classList.remove("hml-show");
      return;
    }
    shown = false;
    overlay.classList.remove("hml-show");
  }

  function check() {
    var nowRunning = isRunning();
    if (nowRunning === running) return;
    running = nowRunning;
    if (running) {
      var fromClick = (Date.now() - lastInteract) < CLICK_WINDOW;
      clearTimeout(showTimer);
      showTimer = setTimeout(function () {
        showTimer = null;
        if (isRunning()) showOverlay();
      }, fromClick ? SHOW_DELAY : LONG_RUN_DELAY);
    } else {
      hideOverlay();  // 실행 종료 → 즉시 해제
    }
  }

  // ── 어떤 상호작용이 '서버를 부르는 클릭'인지 ──────────────────────────
  var CLICK_SELECTOR = [
    "button",
    '[role="button"]',
    '[role="tab"]',
    '[data-baseweb="tab"]',
    '[role="menuitem"]',
    '[role="option"]',
    '[data-baseweb="select"]',
    'label[data-testid="stRadioOption"]',
    'label[data-testid="stCheckbox"]',
    '[data-testid="stRadio"]',
    'label[data-baseweb="checkbox"]',
    'label[data-baseweb="radio"]',
    '[data-testid="stFormSubmitButton"]',
    'input[type="checkbox"]',
    'input[type="radio"]',
    'a[href]'
  ].join(",");

  function isTextEntry(el) {
    if (!el || !el.tagName) return false;
    var tag = el.tagName.toUpperCase();
    if (tag === "TEXTAREA") return true;
    if (tag === "INPUT") {
      var type = (el.getAttribute("type") || "text").toLowerCase();
      return ["checkbox", "radio", "button", "submit", "range", "file", "color"].indexOf(type) === -1;
    }
    return el.isContentEditable === true;
  }

  doc.addEventListener("pointerdown", function (ev) {
    var t = ev.target;
    if (!t || !t.closest) return;
    if (isTextEntry(t)) return;                 // 입력창 클릭·타이핑은 무시
    if (t.closest(CLICK_SELECTOR)) lastInteract = Date.now();
  }, true);

  doc.addEventListener("keydown", function (ev) {
    if (ev.key !== "Enter" && ev.keyCode !== 13) return;
    var t = ev.target;
    if (!t || !t.closest) return;
    // 폼 안에서 Enter 로 제출할 때만 (그 외 타이핑·검색은 무시)
    if (isTextEntry(t) && t.closest('[data-testid="stForm"]')) lastInteract = Date.now();
  }, true);

  // ── 상태 변화 감지: 속성 변경 + 주기 확인(버전 차이 대비) ──────────────
  var observer = null, observedApp = null;

  function watchApp() {
    var app = appEl();
    if (!app || app === observedApp) return;
    if (observer) observer.disconnect();
    observedApp = app;
    observer = new MutationObserver(check);
    observer.observe(app, { attributes: true, attributeFilter: ["data-test-script-state"] });
  }

  var bodyObserver = new MutationObserver(function () {
    watchApp();
    check();
  });
  bodyObserver.observe(doc.body, { childList: true, subtree: false });

  watchApp();
  check();
  setInterval(function () {
    watchApp();
    check();
  }, 120);

  // 이 컴포넌트 iframe 은 화면에 아무것도 그리지 않으므로, 감싸는 요소가
  // 레이아웃 자리(위아래 여백)를 차지하지 않게 흐름에서 빼둔다.
  try {
    var host = window.frameElement && window.frameElement.parentElement;
    if (host) {
      host.style.position = "absolute";
      host.style.width = "0";
      host.style.height = "0";
      host.style.overflow = "hidden";
      host.style.opacity = "0";
      host.style.pointerEvents = "none";
    }
  } catch (e) {}
})();
</script>
"""


def loading_css(accent: str = DEFAULT_ACCENT) -> str:
    """오버레이 CSS. st.markdown(..., unsafe_allow_html=True) 로만 넣는다."""
    css = _CSS_TEMPLATE.replace("__ACCENT__", accent).replace("__TEXT__", LOADING_TEXT)
    return "<style>" + css + "</style>"


def loading_script(accent: str = DEFAULT_ACCENT) -> str:
    """오버레이 JS. components.html(height=0) 로만 넣는다(코드가 화면에 글로 새지 않게)."""
    return (
        _SCRIPT_TEMPLATE.replace("@@MARKER@@", LOADING_MARKER)
        .replace("__TEXT__", LOADING_TEXT)
        .replace("__SHOW__", str(SHOW_DELAY_MS))
        .replace("__LONG__", str(LONG_RUN_DELAY_MS))
        .replace("__SAFETY__", str(SAFETY_TIMEOUT_MS))
        .replace("__CSS_JSON__", json.dumps(loading_css(accent)))
    )


def inject_loading_ui(accent: str = DEFAULT_ACCENT) -> None:
    """앱 진입점에서 한 번 호출한다.

    CSS 는 markdown(unsafe_allow_html=True)으로, JS 는 components.html(iframe)로 넣어
    HTML/JS 코드가 화면에 글자로 노출되지 않게 한다.
    """
    st.markdown(loading_css(accent), unsafe_allow_html=True)
    components.html(loading_script(accent), height=0, scrolling=False)
