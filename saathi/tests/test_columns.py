"""Every column of the official workbook drives something: tests for the less obvious ones
(README rules, Order_Date, Estimated_Monthly_Sales_INR, Preferred_Brands, Low stock, Synthetic_Contact_ID)."""
from __future__ import annotations

from datetime import datetime

import pytest

from app import agent, config, logic
from app.data import MAX_SHARE_OF_SALES, data_notes, load
from app.session import CallSession
from app.store import Store

FILE = config.ROOT / "data" / "Marico_Synthetic_Data_Final.xlsx"
D = load(FILE)


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path)


def test_readme_rules_are_read_and_its_wrong_counts_are_flagged():
    assert {"Order rule", "Unit rule", "Inventory rule", "Pricing rule", "Records"} <= set(D.readme)
    f = [x for x in D.findings if x.startswith("README record counts")]
    assert f and "inventory rows 100 (sheet has 200)" in f[0] and "test scenarios 20 (sheet has 19)" in f[0]


def test_order_date_fixes_the_data_date_and_can_count_from_another_day():
    assert D.data_as_of == "2026-11-20" and D.as_of == "2026-11-20"
    h = D.history["R064"][0]
    assert h["last_order_date"].isoformat() == "2026-10-19" and h["days_since"] == 32
    later = load(FILE, "2026-11-30")
    assert later.as_of == "2026-11-30" and later.history["R064"][0]["days_since"] == 42
    assert any("agree on all 1,000 history rows" in n for n in data_notes(D))
    assert logic.recommend(D, "R064")[0]["last_order_date"] == "2026-10-19"


def test_monthly_sales_caps_suggestions_for_a_small_shop():
    r = D.retailer("R064")
    full = sum(x["suggested_qty"] * x["price"] for x in logic.recommend(D, "R064") if x["in_stock"] and x["due_ratio"] >= 0.8)
    saved = r["monthly_sales"]
    try:
        r["monthly_sales"] = full  # pretend the shop sells only this much a month
        recs = logic.recommend(D, "R064")
        capped = sum(x["suggested_qty"] * x["price"] for x in recs if x["in_stock"] and x["due_ratio"] >= 0.8)
        assert capped <= MAX_SHARE_OF_SALES * full
        assert any("monthly sales" in x["reason"] for x in recs)
    finally:
        r["monthly_sales"] = saved


def test_order_above_half_of_monthly_sales_needs_reconfirmation(store):
    r = dict(D.retailer("R064"), monthly_sales=4000)
    s = CallSession(D, store, r)
    first = s.run_tool("add_or_update_item", {"sku_id": "P001", "quantity": 12})
    assert first["needs_confirmation"] and "monthly sales" in first["error"]
    ok = s.run_tool("add_or_update_item", {"sku_id": "P001", "quantity": 12, "confirm_unusual": True})
    assert ok["ok"] and "large_vs_shop_size" in s.order.flags


def test_preferred_brand_ranks_first_among_alternatives():
    # Livon Serum 100 ml: Set Wet and Parachute Hair Cream are equal "same category" alternatives
    dist = next(d for (d, sku) in D.inventory if sku == "P014" and D.stock(d, "P014")["available"] > 0
                and D.stock(d, "P016")["available"] > 0 and D.stock(d, "P015")["available"] > 0)
    setwet = dict(D.retailer("R064"), brand_prefs=["set wet"])
    para = dict(D.retailer("R064"), brand_prefs=["parachute"])
    order = lambda r: [x["sku_id"] for x in logic.substitutes(D, dist, "P012", limit=6, retailer=r)]
    a, b = order(setwet), order(para)
    assert a.index("P014") < a.index("P016") and b.index("P016") < b.index("P014")
    assert any("a brand they prefer" in x["why"] for x in logic.substitutes(D, dist, "P012", limit=6, retailer=para))


def test_low_stock_is_told_once_as_a_fact(store):
    dist, sku = next(k for k, v in D.inventory.items() if str(v.get("stock_status")).startswith("Low")
                     and D.stock(*k)["available"] > 0)
    r = next(x for x in D.retailers.values() if x["distributor_id"] == dist)
    s = CallSession(D, store, r)
    res = s.run_tool("check_stock", {"sku_id": sku})
    assert "low_stock_note" in res and str(res["available"]) in res["low_stock_note"]
    assert "LOW" in agent.build_context(s)


def test_contact_id_reaches_planner_call_context_and_order_record(store):
    rows = logic.plan_calls(D, datetime(2026, 11, 20, 10, 30))
    assert all(x["contact_id"].startswith("TEST-") for x in rows)
    s = CallSession(D, store, D.retailer("R064"))
    assert "TEST-0064" in agent.build_context(s)
    s.run_tool("add_or_update_item", {"sku_id": "P001", "quantity": 12})
    s.run_tool("read_back_order", {})
    s.run_tool("confirm_order", {})
    rec = store.items["orders"][-1]
    assert rec["contact_id"] == "TEST-0064" and rec["data_as_of"] == "2026-11-20"
