"""Tests against the official Marico synthetic data pack (all 7 sheets)."""
from __future__ import annotations

from datetime import datetime

import pytest

from app import agent, config, logic, testbench
from app.data import load
from app.llm import ScriptedLLM
from app.session import CallSession
from app.store import Store

D = load(config.ROOT / "data" / "Marico_Synthetic_Data_Final.xlsx")


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path)


def live():
    return next(r for r in D.retailers.values() if not r["dnc"])


def test_all_sheets_load_with_official_column_names():
    assert len(D.retailers) == 100 and len(D.products) == 20 and len(D.scenarios) == 19
    assert sum(len(v) for v in D.history.values()) == 1000
    assert len(D.inventory) == 200
    assert {r["retailer_id"] for r in D.retailers.values() if r["dnc"]} == {"R001", "R025", "R082"}
    h = D.history["R001"][0]
    assert h["last_qty"] > 0 and h["avg_monthly_qty"] > 0 and h["days_since"] > 0


def test_stock_uses_retailer_master_distributor():
    r = D.retailer("R003")
    assert r["distributor_id"] == "D001"
    assert D.stock("D001", "P001")["available"] == 134


def test_saffola_gold_litres_follow_readme_unit_rule():
    # README: Saffola Gold is 1-litre packs; 10 litres = 10 units
    assert logic.to_units(D.products["P006"], 10, "litre")[0] == 10
    assert logic.to_units(D.products["P007"], 10, "litre")[0] == 2


def test_recommendations_never_exceed_stock():
    for rid in D.retailers:
        for rec in logic.recommend(D, rid):
            assert rec["suggested_qty"] <= rec["available"]


def test_cross_sell_respects_the_opportunity_field():
    for rid, r in D.retailers.items():
        opp = str(r.get("cross_sell", "")).lower()
        c = logic.cross_sell_candidate(D, rid)
        if "no clear" in opp:
            assert c is None
        elif c and "saffola gold" in opp:
            assert "Saffola Gold" in c["product"]
        elif c and "trade-up" in opp:
            assert "500 ml" in c["product"]
        elif c and "oats" in opp:
            assert "Oats" in c["product"]


def test_boxes_without_case_size_are_not_guessed(store):
    s = CallSession(D, store, live())
    res = s.run_tool("add_or_update_item", {"sku_id": "P002", "quantity": 2, "unit": "case", "source": "retailer"})
    assert not res["ok"] and not s.order.lines


def test_dnc_request_and_insight(store):
    s = CallSession(D, store, live())
    assert s.run_tool("set_do_not_call", {"reason": "asked not to be called"})["ok"]
    assert s.run_tool("log_market_insight", {"category": "competitor_promotion", "details": "buy 2 get 1"})["ok"]
    rows = logic.plan_calls(D, datetime(2026, 11, 20, 12, 30), dnc_requests={s.retailer["retailer_id"]})
    assert next(r for r in rows if r["retailer_id"] == s.retailer["retailer_id"])["status"] == "Do not call"


def test_low_confidence_is_flagged_to_the_agent(store):
    s = CallSession(D, store, live())
    llm = ScriptedLLM(["नमस्ते, क्या मैं सही दुकान से बात कर रहा हूँ?", "माफ़ कीजिए, फिर से बताइए?"])
    agent.start_call(s, llm)
    agent.respond(s, llm, "para... das...", confidence=0.3)
    assert "speech recognition unsure" in s.messages[-2]["content"]


def test_data_audit_finds_the_known_issues():
    text = " ".join(D.findings)
    assert "No owner" in text and "out of stock" in text and "case or box size" in text


def test_every_official_scenario_is_mapped():
    for sc in testbench.scenario_list(D):
        if sc["source"] == "workbook":
            assert sc.get("expected_outcome"), sc["scenario_id"]
            r, _ = testbench._pick_retailer(D, sc)
            assert r and not r["dnc"]
