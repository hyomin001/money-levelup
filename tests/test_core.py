"""core.py 의 계산 로직 단위테스트.

DB·Streamlit 런타임 없이 순수 함수만 검증한다. (Streamlit Cloud의 MongoDB는 건드리지 않는다)
"""
import time
from datetime import date, datetime, timedelta

import pytest

import utils.core as core
from utils.config import EXPENSE_CATEGORIES, IMPULSE_THRESHOLD, LEVERAGE_SIM_DAYS, KST


# ── 공통 픽스처 ─────────────────────────────────────────────────────────────
@pytest.fixture
def user():
    return core.default_user(1_000_000, 500_000)


def _add_expense(user, category, amount, memo="", days_ago=0):
    return core.add_expense(user, category, amount, memo, ts=time.time() - days_ago * 86400)


def _add_income(user, amount, days_ago=0, category="salary"):
    user["real_cash"] += amount
    return core.log_tx(user, {"kind": "income", "category": category, "amount": amount,
                              "memo": "월급", "ts": time.time() - days_ago * 86400})


# ── 표시/날짜 유틸 ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("value,expected", [
    (0, "0원"),
    (1234, "1,234원"),
    (10_000, "1만원"),
    (10_500, "1만 500원"),
    (123_456_789, "1억 2,345만 6,789원"),
    (-5_000, "-5,000원"),
])
def test_format_korean_money(value, expected):
    assert core.format_korean_money(value) == expected


def test_format_korean_money_handles_nan():
    assert core.format_korean_money(float("nan")) == "0원"


def test_add_months_clamps_end_of_month():
    assert core.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert core.add_months(date(2026, 12, 15), 1) == date(2027, 1, 15)
    assert core.add_months(date(2026, 3, 31), 12) == date(2027, 3, 31)


def test_saving_end_date_uses_calendar_months():
    s = core.create_saving("정기적금", "2026-01-31", 6, 1_000_000, 0.03, 0)
    assert s["end"] == "2026-07-31"


# ── 레벨 / XP ───────────────────────────────────────────────────────────────
def test_level_thresholds():
    assert core.get_level(0) == 1
    assert core.get_level(29) == 1
    assert core.get_level(30) == 2
    assert core.get_level(130) == 4
    assert core.get_level(100_000) == 15


def test_xp_progress_ratio():
    level, pct, next_ceil = core.xp_progress(50)   # Lv2 (30~70)
    assert level == 2
    assert 0.4 < pct < 0.6
    assert next_ceil == 70


# ── 가계부 잔액 무결성 ──────────────────────────────────────────────────────
def test_expense_and_delete_restores_balance(user):
    start = user["real_cash"]
    tx_id = core.add_expense(user, "food", 12_000, "점심")
    assert user["real_cash"] == start - 12_000
    assert core.delete_tx(user, tx_id) is True
    assert user["real_cash"] == start
    assert all(t["id"] != tx_id for t in user["tx_log"])


def test_expense_allows_negative_balance(user):
    """가계부는 기록 도구 — 잔액이 부족해도 기록은 막히지 않는다(README 정책)."""
    core.add_expense(user, "shopping", user["real_cash"] + 50_000, "큰 지출")
    assert user["real_cash"] < 0


def test_income_and_delete_restores_balance(user):
    start = user["real_cash"]
    tx_id = core.add_income(user, "salary", 3_000_000, "월급")
    assert user["real_cash"] == start + 3_000_000
    core.delete_tx(user, tx_id)
    assert user["real_cash"] == start


def test_adjust_balance_records_only_difference(user):
    diff = core.adjust_balance(user, 1_230_000)
    assert diff == 230_000
    assert user["real_cash"] == 1_230_000
    assert user["tx_log"][0]["is_adjustment"] is True
    assert core.adjust_balance(user, 1_230_000) == 0


def test_tx_log_is_capped(user):
    for i in range(320):
        _add_expense(user, "food", 1000, f"m{i}")
    assert len(user["tx_log"]) == 300


# ── 예/적금 · 목표 ─────────────────────────────────────────────────────────
def test_saving_progress_time_and_amount():
    start = (core.today_kst() - timedelta(days=60)).isoformat()
    s = core.create_saving("적금", start, 12, 1_200_000, 0.03, 300_000)
    p = core.saving_progress(s)
    assert 0.1 < p["time_pct"] < 0.25
    assert p["amount_pct"] == pytest.approx(0.25)
    assert p["matured"] is False


def test_saving_progress_matured():
    start = (core.today_kst() - timedelta(days=400)).isoformat()
    s = core.create_saving("적금", start, 12, 1_000_000, 0.03, 1_000_000)
    p = core.saving_progress(s)
    assert p["matured"] is True
    assert p["days_left"] == 0


def test_goal_progress_counts_completion_once(user):
    core.set_goal(user, "비상금", 1_000_000, months=6)
    assert core.goal_progress(user)["pct"] == pytest.approx(0.5)   # 저축 50만 / 목표 100만
    user["savings"][0]["amount"] = 1_000_000
    g = core.goal_progress(user)
    assert g["completed"] is True
    assert user["completed_goals_count"] == 1
    core.goal_progress(user)
    assert user["completed_goals_count"] == 1   # 중복 카운트 없음


def test_goal_required_monthly(user):
    core.set_goal(user, "여행", 2_000_000, months=6)
    g = core.goal_progress(user)
    assert g["months_left"] == 6
    assert g["required_monthly"] == pytest.approx((2_000_000 - 500_000) / 6)


# ── 재무 건강 점수 ─────────────────────────────────────────────────────────
def test_financial_health_score_adds_up(user):
    _add_income(user, 3_000_000)
    for _ in range(5):
        _add_expense(user, "food", 20_000)
    fh = core.financial_health_score(user, {"prices": {}})
    assert fh["score"] == sum(b["points"] for b in fh["breakdown"])
    assert 0 <= fh["score"] <= 100
    assert fh["grade"] in "SABCD"


def test_financial_health_no_records_is_low(user):
    fh = core.financial_health_score(user, {"prices": {}})
    assert fh["score"] < 50


# ── 지출 예측 / 예산 ───────────────────────────────────────────────────────
def test_predict_excludes_current_month(user):
    now = time.time()
    # 지난달 1일과 2달 전 1일 기록
    this_month_start = core.month_start_ts()
    last_month_ts = this_month_start - 20 * 86400
    two_months_ts = this_month_start - 50 * 86400
    _add_expense(user, "food", 400_000, "지난달", days_ago=(now - last_month_ts) / 86400)
    _add_expense(user, "food", 200_000, "두달전", days_ago=(now - two_months_ts) / 86400)
    _add_expense(user, "food", 50_000, "이번달")
    fc = core.predict_next_month_expense(user)
    assert fc is not None
    # 진행 중인 이번 달(5만원)이 예측을 끌어내리지 않아야 한다
    assert fc["forecast"] >= 250_000


def test_predict_none_without_records(user):
    assert core.predict_next_month_expense(user) is None


def test_budget_split_needs_and_wants(user):
    _add_income(user, 1_000_000)
    _add_expense(user, "living", 200_000)   # 고정비
    _add_expense(user, "food", 100_000)     # 변동비
    b = core.analyze_budget_50_30_20(user)
    assert b["has_income"] is True
    assert b["needs_amt"] == 200_000
    assert b["wants_amt"] == 100_000
    assert b["needs_ratio"] == pytest.approx(0.2)


def test_budget_ignores_setup_income():
    u = core.default_user(initial_real_cash=5_000_000)
    b = core.analyze_budget_50_30_20(u)
    assert b["income"] == 0          # 초기 잔액 설정은 수입이 아니다
    assert b["has_income"] is False


def test_monthly_budget_status(user):
    core.set_monthly_budget(user, 300_000)
    core.add_expense(user, "food", 100_000)
    st = core.monthly_budget_status(user)
    assert st["configured"] is True
    assert st["spent"] == 100_000
    assert st["remaining"] == 200_000
    assert st["pct"] == pytest.approx(1 / 3)
    assert st["over"] is False
    assert st["daily_allowance"] >= 0


def test_monthly_budget_over(user):
    core.set_monthly_budget(user, 10_000)
    core.add_expense(user, "food", 30_000)
    st = core.monthly_budget_status(user)
    assert st["over"] is True
    assert st["remaining"] == -20_000
    assert st["daily_allowance"] == 0


# ── 내역 필터/요약/CSV ─────────────────────────────────────────────────────
def test_filter_transactions_by_kind_and_query(user):
    _add_expense(user, "food", 12_000, "김치찌개")
    _add_expense(user, "cafe", 4_500, "아메리카노")
    _add_income(user, 3_000_000)
    assert len(core.filter_transactions(user["tx_log"], kind="expense")) == 2
    # 초기 자금 설정 수입 + 월급 = 2건
    assert len(core.filter_transactions(user["tx_log"], kind="income")) == 2
    hit = core.filter_transactions(user["tx_log"], kind="expense", query="김치")
    assert len(hit) == 1 and hit[0]["memo"] == "김치찌개"
    by_cat = core.filter_transactions(user["tx_log"], kind="expense", categories=["cafe"])
    assert len(by_cat) == 1


def test_filter_transactions_date_range(user):
    _add_expense(user, "food", 10_000, "오늘")
    _add_expense(user, "food", 20_000, "옛날", days_ago=100)
    start, end = core.month_range_ts(core.today_kst().year, core.today_kst().month)
    this_month = core.filter_transactions(user["tx_log"], kind="expense", start_ts=start, end_ts=end)
    assert [t["memo"] for t in this_month] == ["오늘"]


def test_filter_transactions_sort_by_amount(user):
    _add_expense(user, "food", 10_000)
    _add_expense(user, "food", 30_000)
    _add_expense(user, "food", 20_000)
    asc = core.filter_transactions(user["tx_log"], kind="expense", sort="amount_asc")
    assert [t["amount"] for t in asc] == [10_000, 20_000, 30_000]


def test_summarize_excludes_adjustments(user):
    _add_expense(user, "food", 10_000)
    core.adjust_balance(user, 2_000_000)     # +100만 보정 (income+is_adjustment)
    s = core.summarize_transactions(core.filter_transactions(user["tx_log"], kind="all"))
    assert s["expense_total"] == 10_000
    assert s["income_total"] == 0


def test_csv_export(user):
    _add_expense(user, "food", 12_000, "점심, 김치찌개")
    csv_text = core.transactions_to_csv(user)
    lines = [ln for ln in csv_text.splitlines() if ln.strip()]
    assert lines[0].startswith("날짜,시각,구분,카테고리,메모,금액")
    # CSV는 시간순(오래된 것부터) — 마지막 줄이 방금 기록한 지출이다
    assert "지출" in lines[-1] and "12000" in lines[-1]
    assert "점심, 김치찌개" in csv_text     # 쉼표가 들어간 메모도 한 셀로 유지
    assert len(lines) == 1 + 2              # 헤더 + (초기 자금 수입, 지출)


def test_recent_expense_presets_unique(user):
    _add_expense(user, "cafe", 4_500, "아메리카노")
    _add_expense(user, "cafe", 4_500, "아메리카노")
    _add_expense(user, "food", 9_000, "김밥")
    presets = core.recent_expense_presets(user, n=3)
    assert len(presets) == 2
    assert presets[0]["memo"] == "김밥"


def test_monthly_expense_series_length_and_flags(user):
    series = core.monthly_expense_series(user, months=6)
    assert len(series) == 6
    assert series[-1]["is_current"] is True
    assert sum(1 for s in series if s["is_current"]) == 1


# ── 구독 감지 / 무지출 스트릭 / 페르소나 ────────────────────────────────────
def test_detect_recurring_subscription_confirmed(user):
    _add_expense(user, "sub", 13_500, "넷플릭스", days_ago=40)
    _add_expense(user, "sub", 13_500, "넷플릭스", days_ago=5)
    subs = core.detect_recurring_subscriptions(user)
    labels = [s["label"] for s in subs["confirmed"]]
    assert "넷플릭스" in labels
    assert subs["monthly_total"] >= 13_500


def test_detect_recurring_subscription_candidate(user):
    _add_expense(user, "sub", 9_900, "멜론")
    subs = core.detect_recurring_subscriptions(user)
    assert [s["label"] for s in subs["candidates"]] == ["멜론"]
    assert subs["confirmed"] == []


def test_no_spend_streak_counts_days(user):
    cal = core.no_spend_streak_calendar(user)
    assert cal["current_streak"] >= 1     # 오늘 지출이 없으면 최소 1일


def test_no_spend_streak_resets_on_spend(user):
    core.add_expense(user, "food", 5_000, "간식")
    cal = core.no_spend_streak_calendar(user)
    assert cal["current_streak"] == 0


def test_spending_persona_no_data(user):
    assert core.spending_persona(user)["id"] == "no_data"


def test_spending_persona_cafe(user):
    for i in range(4):
        _add_expense(user, "cafe", 50_000, f"커피{i}")
    _add_expense(user, "food", 10_000, "밥")
    assert core.spending_persona(user)["id"] == "caffeine"


# ── 노후 설계 ──────────────────────────────────────────────────────────────
def test_estimate_retirement_no_return_no_saving():
    r = core.estimate_retirement(30, 40, 10_000_000, 0, 0.0, 2_000_000, 0.0)
    assert r["years"] == 10
    assert r["projected_corpus"] == pytest.approx(10_000_000)
    assert r["needed_corpus"] == pytest.approx(2_000_000 * 12 * 25)


def test_estimate_retirement_required_monthly():
    r = core.estimate_retirement(30, 60, 0, 300_000, 5.0, 2_500_000, 2.0)
    assert r["required_monthly"] > 0
    # 요구 저축액을 그대로 넣으면 목표에 근접해야 한다
    r2 = core.estimate_retirement(30, 60, 0, r["required_monthly"], 5.0, 2_500_000, 2.0)
    assert r2["projected_corpus"] == pytest.approx(r2["needed_corpus"], rel=1e-6)


# ── 리스크 체험관 ──────────────────────────────────────────────────────────
def test_scam_score_keeps_best(user):
    core.record_scam_answer(user, "leading_room", 0)      # 0점
    core.record_scam_answer(user, "leading_room", 2)      # 10점
    core.record_scam_answer(user, "leading_room", 1)      # 5점 — 낮아지면 안 됨
    assert user["risk_lab"]["scam_scores"]["leading_room"] == 10
    s = core.scam_lab_summary(user)
    assert s["total"] == 10 and s["completed"] == 1


def test_leverage_simulation_structure():
    r = core.run_leverage_simulation("DIGITAL", 10)
    assert len(r["equity_lev"]) == LEVERAGE_SIM_DAYS + 1
    assert len(r["equity_base"]) == LEVERAGE_SIM_DAYS + 1
    assert r["equity_base"][0] == r["seed"]
    if r["liquidated"]:
        assert r["final_lev"] == 0.0
    else:
        assert r["final_lev"] > 0


def test_leverage_liquidation_zeroes_after_day():
    # 청산되면 그 뒤 평가액은 0으로 고정된다 (같은 시세로 1배 계좌는 계속 움직임)
    for _ in range(20):
        r = core.run_leverage_simulation("DIGITAL", 10)
        if r["liquidated"]:
            idx = r["liquidated_day"]
            assert r["equity_lev"][idx] == 0.0
            assert all(v == 0.0 for v in r["equity_lev"][idx:])
            assert any(v != 0.0 for v in r["equity_base"][idx:])
            break


def test_crisis_sell_all_freezes_value(user):
    path = core.get_crisis_path("corona_2020")
    scenario = core.CRISIS_BY_ID["corona_2020"]
    decisions = {d: "sell_all" for d in scenario["decision_days"]}
    r = core.simulate_crisis_decisions("corona_2020", decisions)
    d0 = scenario["decision_days"][0]
    assert r["user_curve"][d0] == pytest.approx(r["user_curve"][-1])


def test_crisis_buy_more_increases_principal(user):
    scenario = core.CRISIS_BY_ID["corona_2020"]
    decisions = {d: "buy_more" for d in scenario["decision_days"]}
    r = core.simulate_crisis_decisions("corona_2020", decisions)
    assert r["principal"] == 1_000_000 + 1_000_000 * len(scenario["decision_days"])


# ── PIN 보안 ───────────────────────────────────────────────────────────────
def test_pin_hash_roundtrip():
    h = core.make_pin_hash("1234")
    assert h.startswith("pbkdf2_sha256$")
    assert core._check_pin_hash(h, "1234") == (True, "v2")
    assert core._check_pin_hash(h, "0000")[0] is False


def test_pin_hashes_are_salted():
    assert core.make_pin_hash("1234") != core.make_pin_hash("1234")


def test_legacy_pin_hash_is_still_accepted():
    """이 기능 추가 전에 저장된 v1 해시도 계속 로그인돼야 한다."""
    legacy = core._hash_pin_legacy("1234")
    assert core._check_pin_hash(legacy, "1234") == (True, "v1")
    assert core._check_pin_hash(legacy, "9999")[0] is False


def test_verify_pin_new_user(monkeypatch):
    monkeypatch.setattr(core, "load_doc", lambda *a, **k: None)
    ok, err, mode = core.verify_pin("new_2000", "1234")
    assert ok is True and err is None and mode == "new"


def test_verify_pin_matches(monkeypatch):
    doc = {"pin_hash": core.make_pin_hash("2468")}
    monkeypatch.setattr(core, "load_doc", lambda *a, **k: doc)
    monkeypatch.setattr(core, "update_fields", lambda *a, **k: True)
    assert core.verify_pin("u", "2468")[0] is True
    ok, err, _ = core.verify_pin("u", "1357")
    assert ok is False and "일치" in err


def test_verify_pin_locks_after_repeated_failures(monkeypatch):
    doc = {"pin_hash": core.make_pin_hash("2468")}

    def fake_update(_collection, _key, fields):
        doc.update(fields)          # 실제 DB처럼 다음 조회에 반영
        return True

    monkeypatch.setattr(core, "load_doc", lambda *a, **k: dict(doc, pin_guard=doc.get("pin_guard")))
    monkeypatch.setattr(core, "update_fields", fake_update)
    for _ in range(core.MAX_PIN_FAILS):
        assert core.verify_pin("u", "0000")[0] is False
    assert doc["pin_guard"]["locked_until"] > time.time()
    # 잠긴 뒤에는 올바른 PIN도 막힌다
    ok, err, mode = core.verify_pin("u", "2468")
    assert ok is False and mode == "locked"
    assert "잠겼" in err


# ── 기본 유저 / 마이그레이션 ───────────────────────────────────────────────
def test_default_user_initial_amounts():
    u = core.default_user(2_000_000, 3_000_000)
    assert u["real_cash"] == 2_000_000
    assert core.total_saving_amount(u) == 3_000_000
    assert u["mock_cash"] > 0


def test_fill_defaults_adds_missing_nested_keys():
    old = {"real_cash": 0, "risk_lab": {"scam_scores": {}}}
    core._fill_defaults(old, core.default_user())
    assert "leverage_trials" in old["risk_lab"]
    assert old["risk_lab"]["scam_scores"] == {}
    assert old["monthly_budget"] == 0


def test_impulse_flow(user):
    core.create_pending_impulse(user, "shopping", 80_000, "충동")
    pend = core.pending_impulses_view(user)
    assert len(pend) == 1 and pend[0]["ready"] is False
    start = user["real_cash"]
    core.resolve_pending_impulse(user, pend[0]["id"], "confirm")
    assert user["real_cash"] == start - 80_000
    assert user["pending_impulses"] == []


def test_impulse_cancel_increments_counter(user):
    core.create_pending_impulse(user, "shopping", 80_000, "참음")
    pid = user["pending_impulses"][0]["id"]
    core.resolve_pending_impulse(user, pid, "cancel")
    assert user["impulse_cancel_count"] == 1
    assert user["real_cash"] == 1_000_000


def test_impulse_threshold_constant():
    assert IMPULSE_THRESHOLD == 50_000


def test_category_ids_are_unique():
    ids = [c["id"] for c in EXPENSE_CATEGORIES]
    assert len(ids) == len(set(ids))
