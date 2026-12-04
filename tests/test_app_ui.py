"""Streamlit 화면(AppTest) 통합 테스트.

실제 브라우저 없이 앱 스크립트를 실행해 각 탭이 예외 없이 그려지는지,
핵심 입력(지출 기록·예산·모의투자 매수/매도·목표 설정)이 상태에 반영되는지 확인한다.
secrets.toml이 없는 환경(CI)에서도 돌아가야 하므로 DB·AI 없이 동작하는 경로만 다룬다.
"""
import pytest
from streamlit.testing.v1 import AppTest

from utils.config import GUIDE_SECTIONS
from utils.core import default_user

TABS = ["📖 가이드", "📊 대시보드", "🧭 투자성향", "📈 모의투자", "🧾 가계부", "🎯 목표저축",
        "🏦 예/적금", "🚨 리스크 체험관", "🧓 노후 준비", "🤖 AI 코치", "💬 AI 상담", "🏅 뱃지"]


def make_app(with_user=True):
    at = AppTest.from_file("app.py", default_timeout=90)
    if with_user:
        u = default_user(1_000_000, 500_000)
        u["guide_seen"] = True
        at.session_state["profile"] = {"name": "테스터", "birth_year": 2000, "uid": "pytest_2000"}
        at.session_state["user"] = u
    at.run()
    return at


def click_key(at, key):
    for b in at.button:
        if b.key == key:
            b.click()
            return True
    return False


def test_landing_renders_without_secrets():
    at = make_app(with_user=False)
    assert not at.exception
    assert any(b.label == "시작하기" for b in at.button)


def test_landing_rejects_bad_pin_format():
    at = make_app(with_user=False)
    at.text_input[0].set_value("테스터")
    at.text_input[1].set_value("12")
    at.button[0].click().run()
    assert at.error and "4자리" in at.error[0].value


def test_landing_login_creates_profile():
    at = make_app(with_user=False)
    at.text_input[0].set_value("테스터")
    at.text_input[1].set_value("1234")
    at.number_input[1].set_value(300_000)     # 초기 지갑 잔액
    at.number_input[2].set_value(200_000)     # 초기 예/적금
    at.button[0].click().run()
    assert not at.exception
    assert "profile" in at.session_state
    assert at.session_state["user"]["real_cash"] == 300_000
    assert at.session_state["user"]["pin_hash"].startswith("pbkdf2_sha256$")
    # 첫 방문 가이드가 뜬다
    assert any(b.label == "🚀 이제 시작할게요!" for b in at.button)


@pytest.mark.parametrize("tab", TABS)
def test_each_tab_renders(tab):
    at = make_app()
    at.radio(key="_active_nav").set_value(tab).run()
    assert not at.exception, f"{tab} 탭에서 예외: {[e.value for e in at.exception]}"


def test_guide_body_renders_as_markdown():
    """가이드 본문이 HTML 덩어리로 뭉개져 '**'나 '-'가 글자로 보이던 문제 회귀 방지."""
    at = make_app()
    at.radio(key="_active_nav").set_value("📖 가이드").run()
    bodies = [m.value or "" for m in at.markdown]
    first = GUIDE_SECTIONS[0]["body"][:40]
    assert any(first in b for b in bodies)
    assert not any(b.startswith('<span class="guide-step-num">1</span>') and first in b for b in bodies)


def test_expense_record_updates_balance_and_toast():
    at = make_app()
    at.radio(key="_active_nav").set_value("🧾 가계부").run()
    at.number_input(key="exp_amount").set_value(12_000)
    at.text_input(key="exp_memo").set_value("점심")
    assert click_key(at, "exp_save")
    at.run()
    u = at.session_state["user"]
    assert u["real_cash"] == 988_000
    assert u["tx_log"][0]["memo"] == "점심"
    assert any("기록 완료" in t.value for t in at.toast)


def test_expense_over_balance_is_allowed():
    at = make_app()
    at.radio(key="_active_nav").set_value("🧾 가계부").run()
    at.number_input(key="exp_amount").set_value(2_000_000)
    click_key(at, "exp_save")
    at.run()
    # 5만원 이상이라 먼저 쿨다운 제안이 뜨고, '지금 바로 기록하기'를 눌러도 막히지 않아야 한다
    click_key(at, "draft_now")
    at.run()
    assert at.session_state["user"]["real_cash"] == -1_000_000


def test_large_expense_goes_to_cooldown():
    at = make_app()
    at.radio(key="_active_nav").set_value("🧾 가계부").run()
    at.number_input(key="exp_amount").set_value(80_000)
    click_key(at, "exp_save")
    at.run()
    # 5만원 이상은 바로 기록되지 않고 쿨다운 제안으로 넘어간다
    assert at.session_state["user"]["real_cash"] == 1_000_000
    assert "draft_cooldown" in [b.key for b in at.button]
    click_key(at, "draft_cooldown")
    at.run()
    assert len(at.session_state["user"]["pending_impulses"]) == 1


def test_budget_setting():
    at = make_app()
    at.radio(key="_active_nav").set_value("🧾 가계부").run()
    at.number_input(key="budget_input").set_value(600_000)
    click_key(at, "budget_save")
    at.run()
    assert at.session_state["user"]["monthly_budget"] == 600_000
    assert any(m.label == "남은 예산" for m in at.metric)


def test_income_added_to_balance():
    at = make_app()
    at.radio(key="_active_nav").set_value("🧾 가계부").run()
    at.number_input(key="income_amt").set_value(500_000)
    at.text_input(key="income_memo").set_value("월급")
    click_key(at, "income_save")
    at.run()
    assert at.session_state["user"]["real_cash"] == 1_500_000


def test_ledger_filters_do_not_crash():
    at = make_app()
    at.radio(key="_active_nav").set_value("🧾 가계부").run()
    at.text_input(key="tx_query").set_value("없는메모")
    at.run()
    assert not at.exception
    assert any("조건에 맞는 내역이 없어요" in i.value for i in at.info)


def test_buy_and_sell_stock():
    at = make_app()
    at.radio(key="_active_nav").set_value("📈 모의투자").run()
    at.number_input(key="buy_qty_KODEX200").set_value(2)
    click_key(at, "buy_KODEX200")
    at.run()
    u = at.session_state["user"]
    assert u["portfolio"]["KODEX200"]["qty"] == 2
    assert u["mock_cash"] < 3_000_000
    click_key(at, "sell_all_KODEX200")
    at.run()
    assert "KODEX200" not in at.session_state["user"]["portfolio"]


def test_goal_setting_with_months():
    at = make_app()
    at.radio(key="_active_nav").set_value("🎯 목표저축").run()
    at.text_input[0].set_value("비상금")
    at.number_input[0].set_value(2_000_000)
    at.number_input[1].set_value(6)
    for b in at.button:
        if b.label == "목표 설정":
            b.click()
            break
    at.run()
    goal = at.session_state["user"]["goal"]
    assert goal["name"] == "비상금" and goal["months"] == 6


def test_leverage_simulation_runs():
    at = make_app()
    at.radio(key="_active_nav").set_value("🚨 리스크 체험관").run()
    for b in at.button:
        if "시뮬레이션 실행" in b.label:
            b.click()
            break
    at.run()
    assert not at.exception
    assert at.session_state["user"]["risk_lab"]["leverage_trials"] == 1


def test_report_card_html_has_no_unrendered_placeholders():
    from app import build_report_card_html
    u = default_user(1_000_000, 500_000)
    html_doc = build_report_card_html(u, {"prices": {}}, "테스터")
    assert html_doc.startswith("<!DOCTYPE html>")
    assert "테스터님의 머니레벨업 리포트 카드" in html_doc
    assert "{grade" not in html_doc and "None원" not in html_doc
