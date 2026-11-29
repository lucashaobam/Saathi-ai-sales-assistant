"""Offline tests: business logic + a full scripted call (no API key needed).

Run:  python -m pytest -q
"""
from __future__ import annotations

from datetime import datetime

import pytest

from app import agent, config, logic
from app.data import load, parse_pack
from app.llm import ScriptedLLM
from app.session import CallSession, detect_lang
from app.store import Store

DATA = load(config.ROOT / "data" / "marico_synthetic_workbook.xlsx")  # fixed fixture for these tests


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path)


def hindi_retailer_at(dist: str):
    return next(r for r in DATA.retailers.values() if r["distributor_id"] == dist and not r["dnc"])


# ------------------------------------------------------------------ data
def test_workbook_loads():
    assert len(DATA.retailers) == 100
    assert len(DATA.products) == 20
    assert sum(len(v) for v in DATA.history.values()) > 900
    assert all(r["distributor_id"] for r in DATA.retailers.values())


def test_parse_pack():
    assert parse_pack("500 ml") == (500, "ml")
    assert parse_pack("1 L") == (1000, "ml")
    assert parse_pack("1 kg") == (1000, "g")
    assert parse_pack("38 g") == (38, "g")


# ------------------------------------------------------------------ units
def test_units():
    p200 = DATA.products["SKU02"]            # Parachute 200 ml, 24 per case
    assert logic.to_units(p200, 10, "piece")[0] == 10
    assert logic.to_units(p200, 2, "dozen")[0] == 24
    assert logic.to_units(p200, 10, "case")[0] == 240
    saffola1l = DATA.products["SKU09"]
    assert logic.to_units(saffola1l, 10, "litre")[0] == 10
    jar5l = DATA.products["SKU10"]
    assert logic.to_units(jar5l, 10, "litre")[0] == 2
    with pytest.raises(logic.UnitError):
        logic.to_units(jar5l, 7, "litre")    # 1.4 jars: must ask
    with pytest.raises(logic.UnitError):
        logic.to_units(p200, 1, "kg")        # oil is not sold by kg


# ------------------------------------------------------------------ search
@pytest.mark.parametrize("q,sku", [("Parachute 500 ml", "SKU03"), ("saffola gold 1 litre", "SKU09"),
                                   ("nariyal tel 200 ml", "SKU02"), ("masala oats 500 g", "SKU14"),
                                   ("set wet gel", "SKU18")])
def test_search(q, sku):
    assert logic.search_products(DATA, q)[0]["sku_id"] == sku


# ------------------------------------------------------------------ planner
def test_planner_respects_dnc_and_windows():
    rows = logic.plan_calls(DATA, datetime(2026, 11, 25, 10, 30))
    by = {r["retailer_id"]: r for r in rows}
    for r in DATA.retailers.values():
        if r["dnc"]:
            assert by[r["retailer_id"]]["status"] == "Do not call"
    now = [r for r in rows if r["status"] == "Call now"]
    assert now, "someone should be callable at 10:30"
    assert all(r["due_ratio"] >= logic.DUE_THRESHOLD for r in now)
    pri = [r["priority"] for r in now]
    assert pri == sorted(pri, reverse=True)


# ------------------------------------------------------------------ recommend
def test_recommendations_capped_by_stock():
    r = hindi_retailer_at("D01")
    for rec in logic.recommend(DATA, r["retailer_id"]):
        assert rec["suggested_qty"] <= rec["available"]
        if not rec["in_stock"]:
            assert rec["suggested_qty"] == 0


def test_cross_sell_is_new_and_in_stock():
    for rid in list(DATA.retailers)[:30]:
        c = logic.cross_sell_candidate(DATA, rid)
        if c:
            r = DATA.retailer(rid)
            assert c["sku_id"] not in {h["sku_id"] for h in DATA.history[rid]}
            assert DATA.stock(r["distributor_id"], c["sku_id"])["available"] > 0


# ------------------------------------------------------------------ session tools
def test_stock_cap_and_out_of_stock(store):
    s = CallSession(DATA, store, hindi_retailer_at("D01"))
    res = s.run_tool("add_or_update_item", {"sku_id": "SKU09", "quantity": 5, "unit": "piece", "source": "retailer"})
    assert not res["ok"] and res["available"] == 0 and res["substitutes"]
    res = s.run_tool("add_or_update_item", {"sku_id": "SKU03", "quantity": 30, "unit": "piece", "source": "retailer"})
    assert not res["ok"] and res["available"] == 18
    res = s.run_tool("add_or_update_item", {"sku_id": "SKU03", "quantity": 18, "unit": "piece", "source": "retailer"})
    assert res["ok"]
    assert store.items["unmet_demand"], "unmet demand should be logged"


def test_confirm_requires_fresh_readback(store):
    s = CallSession(DATA, store, hindi_retailer_at("D02"))
    s.run_tool("add_or_update_item", {"sku_id": "SKU01", "quantity": 12, "unit": "piece", "source": "retailer"})
    assert not s.run_tool("confirm_order", {})["ok"]
    s.run_tool("read_back_order", {})
    s.run_tool("add_or_update_item", {"sku_id": "SKU01", "quantity": 15, "unit": "piece", "source": "retailer"})
    assert not s.run_tool("confirm_order", {})["ok"], "change after read-back must force a new read-back"
    s.run_tool("read_back_order", {})
    res = s.run_tool("confirm_order", {})
    assert res["ok"] and store.items["orders"][0]["lines"][0]["qty_units"] == 15


def test_one_cross_sell_and_none_after_complaint(store):
    s = CallSession(DATA, store, hindi_retailer_at("D05"))
    s.run_tool("add_or_update_item", {"sku_id": "SKU02", "quantity": 12, "unit": "piece", "source": "retailer"})
    assert s.run_tool("offer_cross_sell", {})["ok"]
    assert not s.run_tool("offer_cross_sell", {})["ok"]
    s2 = CallSession(DATA, store, hindi_retailer_at("D05"))
    s2.run_tool("log_complaint", {"category": "wrong_item", "details": "100 ml instead of 200 ml"})
    s2.run_tool("add_or_update_item", {"sku_id": "SKU02", "quantity": 12, "unit": "piece", "source": "retailer"})
    assert not s2.run_tool("offer_cross_sell", {})["ok"]


def test_unusual_quantity_needs_reconfirm(store):
    r = next(r for r in DATA.retailers.values() if not r["dnc"] and r["distributor_id"] != "D01")
    h = max(DATA.history[r["retailer_id"]], key=lambda x: x["avg_monthly_qty"])
    avail = DATA.stock(r["distributor_id"], h["sku_id"])["available"]
    qty = min(avail, int(h["avg_monthly_qty"] * 3) + 13)
    if qty <= logic.UNUSUAL_X_AVG * h["avg_monthly_qty"]:
        pytest.skip("not enough stock to trigger")
    s = CallSession(DATA, store, r)
    res = s.run_tool("add_or_update_item", {"sku_id": h["sku_id"], "quantity": qty, "unit": "piece", "source": "retailer"})
    assert res.get("needs_confirmation")
    res = s.run_tool("add_or_update_item", {"sku_id": h["sku_id"], "quantity": qty, "unit": "piece",
                                            "source": "retailer", "confirm_unusual": True})
    assert res["ok"] and any(f.startswith("unusual_quantity") for f in s.order.flags)


def test_language_detection():
    assert detect_lang("नमस्ते शर्मा जी") == "hi-IN"
    assert detect_lang("Yes please send 10 pieces") == "en-IN"
    assert detect_lang("வணக்கம்") == "ta-IN"


# ------------------------------------------------------------------ full scripted call
def test_full_call_flow_with_scripted_llm(store):
    r = hindi_retailer_at("D02")
    llm = ScriptedLLM([
        "नमस्ते जी, Marico से Saathi बोल रहा हूँ। क्या दो मिनट बात कर सकते हैं?",
        [("add_or_update_item", {"sku_id": "SKU02", "quantity": 1, "unit": "case", "source": "retailer"})],
        "1 box मतलब 24 piece, ठीक है? और कुछ?",
        [("read_back_order", {})],
        "आपका ऑर्डर: Parachute 200 ml के 24 piece। कन्फर्म कर दूँ?",
        [("confirm_order", {})],
        [("end_call", {"outcome": "order"})],
        "धन्यवाद जी, WhatsApp पर summary भेज दी है। नमस्ते!",
    ])
    s = CallSession(DATA, store, r)
    first = agent.start_call(s, llm)
    assert "Marico" in first["reply"]
    out = agent.respond(s, llm, "Parachute 200 ml ka ek box bhej do")
    assert s.order.lines["SKU02"]["qty"] == 24
    agent.respond(s, llm, "bas itna hi")
    out = agent.respond(s, llm, "haan confirm karo")
    assert s.order.status == "confirmed" and s.ended and s.outcome == "order"
    assert out["state"]["whatsapp"]
    o = store.items["orders"][0]
    assert {"order_id", "retailer_id", "distributor_id", "lines", "order_value_inr", "confirmation_status"} <= set(o)
    assert o["order_value_inr"] == round(24 * DATA.products["SKU02"]["price"], 2)
    assert store.dashboard()["orders"] == 1
