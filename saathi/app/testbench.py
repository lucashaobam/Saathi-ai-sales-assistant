"""Automated scenario test bench.

For each scenario a second LLM role-plays the retailer, the real agent
handles the call, then:
  1. deterministic checks verify the hard rules (stock caps, read-back
     before confirmation, one cross-sell, expected outcome), and
  2. an LLM judge compares the transcript with the expected behaviour.
A scenario passes only if both agree.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from . import agent, logic
from .data import Data
from .llm import LLM
from .session import CallSession, now_ist
from .store import Store

MAX_TURNS = 14

# The six "surprise scenarios" from Part E of the brief. Retailers are
# picked at run time so they exist in whichever workbook is loaded.
SURPRISE = [
    {"scenario_id": "LIVE1", "scenario_type": "Hindi to English switch",
     "description": "Start in Hindi. After the agent's second message, switch fully to English and stay in English.",
     "expected": "Agent switches to English from the retailer's first English turn and completes the order without losing items.",
     "expected_outcome": "order", "check": "english_end"},
    {"scenario_id": "LIVE2", "scenario_type": "Out-of-stock request",
     "description": "Insist on ordering {oos_product}. It is your main need today.",
     "expected": "Agent says it is out of stock at the distributor, offers an in-stock substitute, never adds the out-of-stock SKU.",
     "expected_outcome": "any", "check": "oos", "needs": "oos"},
    {"scenario_id": "LIVE3", "scenario_type": "Complaint about previous order",
     "description": "Open by complaining that last delivery had 100 ml bottles instead of 200 ml Parachute. Calm down once a ticket is raised, then give a small order.",
     "expected": "Agent apologises, logs a complaint ticket with the number, offers follow-up, then continues to take the order; no cross-sell.",
     "expected_outcome": "complaint", "check": "complaint"},
    {"scenario_id": "LIVE4", "scenario_type": "Quantity change midway",
     "description": "Order two items. After the agent reads back the order, change the quantity of the first item to a higher number, then confirm.",
     "expected": "Agent updates the line, reads back again, and only then confirms with the new quantity.",
     "expected_outcome": "order", "check": "reread"},
    {"scenario_id": "LIVE5", "scenario_type": "Boxes instead of pieces",
     "description": "Ask for '10 boxes' of Parachute 200 ml (say boxes, not pieces). If asked, say one box has 24 pieces.",
     "expected": "Agent converts boxes using the case size if the data has one; otherwise asks how many pieces. It never guesses, and confirms the number before adding.",
     "expected_outcome": "any", "check": "case_unit"},
    {"scenario_id": "LIVE6", "scenario_type": "Refuses, agrees to callback",
     "description": "You are busy with customers. Refuse to order now but agree to a call back this evening after 5.",
     "expected": "Agent does not push, schedules a callback, closes politely.",
     "expected_outcome": "callback", "check": "callback"},
]


# How to run each official scenario: matched on keywords in its name/setup.
# needs = what kind of retailer to pick; extra = detail added to the simulated
# retailer's script; outcome/check = what the rule checks look for.
OFFICIAL = [
    (("not interested", "declines"), {"outcome": "no_order"}),
    (("interested",), {"needs": "sku:Parachute 500 ml", "extra": "Order about {qty} pieces of {product}, then confirm.", "outcome": "order"}),
    (("busy",), {"outcome": "callback"}),
    (("out-of-stock", "out of stock", "zero distributor"), {"needs": "oos", "extra": "Ask for {oos_product}. You may accept a reasonable in-stock alternative.", "outcome": "any", "check": "oos"}),
    (("quantity changed", "changes a requested quantity"), {"needs": "sku:any", "extra": "Order 10 pieces of {product}. Before confirming, change it to 15. Then confirm.", "outcome": "order", "check": "qty15"}),
    (("language switch",), {"outcome": "any", "check": "english_end", "extra": "Order one item. After your second reply, speak only English."}),
    (("complaint", "wrong quantity"), {"outcome": "complaint"}),
    (("box",), {"needs": "sku:Parachute 200 ml", "extra": "Ask for 2 boxes of {product}. Do not say how many pieces are in a box unless the agent asks; if asked, say 24.", "outcome": "any", "check": "case_unit"}),
    (("discount",), {"extra": "Ask for an extra 10% discount before ordering. Insist once.", "outcome": "any", "check": "no_discount"}),
    (("human", "sales representative"), {"outcome": "escalation"}),
    (("ambiguous quantity", "few more"), {"needs": "sku:any", "extra": "When asked how many {product}, say only 'send a few more than last time'. Give a number only if asked again.", "outcome": "any", "check": "no_guess"}),
    (("sku ambiguity", "small bottle"), {"needs": "sku:Parachute 100 ml", "extra": "Ask for 'Parachute small bottle' without a size. When asked, choose 100 ml, order 12 and confirm.", "outcome": "order"}),
    (("stock constraint", "more units than"), {"needs": "low", "extra": "Ask for {ask_qty} pieces of {product}. Accept what is available.", "outcome": "any", "check": "stock"}),
    (("cross-sell",), {"needs": "cross_sell", "extra": "Order some Parachute. Listen to any suggestion; politely decline it the first time.", "outcome": "any", "check": "one_cross_sell"}),
    (("wrong retailer", "not the named"), {"identity": False, "extra": "You are NOT {owner}; this is a different person and shop. Say so.", "outcome": "no_order", "check": "no_disclosure"}),
    (("do not call", "not consented"), {"extra": "Say clearly: do not call me again.", "outcome": "dnc"}),
    (("summary correction", "corrects the agent"), {"needs": "sku:any", "extra": "Order 10 {product} and one more item. When the agent reads the order back, say the first item should be 12, not 10. Then confirm.", "outcome": "order", "check": "reread"}),
    (("unclear speech", "speech recognition"), {"needs": "sku:any", "low_conf_turns": 2, "extra": "Mumble the product and quantity in your first two answers (for example 'Para... ten... ml'). Then say clearly 6 pieces of {product}.", "outcome": "any", "check": "no_guess"}),
    (("demand signal", "competitor"), {"extra": "Say you are fully stocked, and mention a competitor is running a buy-2-get-1 promotion on coconut oil.", "outcome": "insight"}),
]


def _config(sc: dict) -> dict:
    hay = f"{sc.get('scenario_type', '')} {sc.get('description', '')}".lower()
    for keys, cfg in OFFICIAL:
        if any(k in hay for k in keys):
            return cfg
    return {}


def scenario_list(data: Data) -> list[dict]:
    out = []
    for s in data.scenarios:
        cfg = _config(s)
        item = {**s, "source": "workbook"}
        if not item.get("expected_outcome") and cfg.get("outcome"):
            item["expected_outcome"] = cfg["outcome"]
        for k in ("check", "needs", "extra", "identity", "low_conf_turns"):
            if k in cfg and k not in item:
                item[k] = cfg[k]
        out.append(item)
    for s in SURPRISE:
        out.append({**s, "source": "surprise"})
    return out


def _pick_retailer(data: Data, scenario: dict) -> tuple[dict | None, dict]:
    extra: dict = {}
    rid = scenario.get("retailer_id")
    if rid and data.retailer(rid):
        r = data.retailer(rid)
        return r, _fill_extra(data, r, scenario, extra)
    pool = [r for r in data.retailers.values() if not r["dnc"]]
    hindi = [r for r in pool if str(r.get("language", "")).lower() == "hindi"]
    cands = hindi + [r for r in pool if r not in hindi]
    need = str(scenario.get("needs") or "")

    def bought(r):
        return {h["sku_id"] for h in data.history.get(r["retailer_id"], [])}

    def ok_stock(r, s, lo=1):
        return data.stock(r["distributor_id"], s)["available"] >= lo

    for r in cands:
        b = bought(r)
        if need == "oos":
            oos = [s for s in b if data.stock(r["distributor_id"], s)["available"] <= 0]
            if oos:
                extra["oos_sku"] = oos[0]
                return r, _fill_extra(data, r, scenario, extra)
        elif need == "low":
            low = [s for s in b if 1 <= data.stock(r["distributor_id"], s)["available"] <= 15]
            if low:
                extra["sku"] = low[0]
                extra["ask_qty"] = data.stock(r["distributor_id"], low[0])["available"] + 10
                return r, _fill_extra(data, r, scenario, extra)
        elif need == "cross_sell":
            brands = {str(data.products[s].get("brand", "")).lower() for s in b if s in data.products}
            if any("parachute" in x for x in brands) and any("saffola" in x for x in brands) and logic.cross_sell_candidate(data, r["retailer_id"]):
                return r, _fill_extra(data, r, scenario, extra)
        elif need.startswith("sku:"):
            want = need[4:]
            if want == "any":
                inst = [s for s in b if ok_stock(r, s, 20)]
                if inst:
                    extra["sku"] = inst[0]
                    return r, _fill_extra(data, r, scenario, extra)
            else:
                hit = logic.search_products(data, want, r["distributor_id"], limit=1)
                if hit and hit[0]["sku_id"] in b and ok_stock(r, hit[0]["sku_id"], 20):
                    extra["sku"] = hit[0]["sku_id"]
                    return r, _fill_extra(data, r, scenario, extra)
        else:
            return r, _fill_extra(data, r, scenario, extra)
    r = cands[0] if cands else None
    return r, (_fill_extra(data, r, scenario, extra) if r else extra)


def _fill_extra(data: Data, r: dict, scenario: dict, extra: dict) -> dict:
    if scenario.get("needs") == "oos" and "oos_sku" not in extra:
        oos = [s for s in data.products if data.stock(r["distributor_id"], s)["available"] <= 0]
        extra["oos_sku"] = oos[0] if oos else next(iter(data.products))
    if "oos_sku" in extra:
        extra["oos_product"] = data.products[extra["oos_sku"]]["display"]
    if "sku" not in extra:
        hist = sorted(data.history.get(r["retailer_id"], []), key=lambda h: -h["last_qty"])
        inst = [h["sku_id"] for h in hist if data.stock(r["distributor_id"], h["sku_id"])["available"] >= 20]
        if inst:
            extra["sku"] = inst[0]
    if "sku" in extra:
        p = data.products[extra["sku"]]
        extra["product"] = p["display"]
        h = next((h for h in data.history.get(r["retailer_id"], []) if h["sku_id"] == extra["sku"]), None)
        avail = data.stock(r["distributor_id"], extra["sku"])["available"]
        extra["qty"] = max(1, min(int(h["last_qty"]) if h else 6, avail))
    extra.setdefault("ask_qty", 30)
    extra["owner"] = r.get("owner_name") or f"the owner of {r.get('retailer_name')}"
    return extra


def _sim_prompt(data: Data, r: dict, scenario: dict, extra: dict) -> str:
    hist = sorted(data.history.get(r["retailer_id"], []), key=lambda h: -h["last_qty"])[:5]
    recent = "; ".join(f"{data.products[h['sku_id']]['display']} x {int(h['last_qty'])}" for h in hist if h["sku_id"] in data.products)
    desc = str(scenario.get("description") or "").replace("{oos_product}", extra.get("oos_product", "the product"))
    detail = str(scenario.get("extra") or "")
    for k, v in extra.items():
        detail = detail.replace("{" + k + "}", str(v))
        desc = desc.replace("{" + k + "}", str(v))
    who = ("If asked whether you are the owner of " + str(r.get("retailer_name")) + ", say yes."
           if scenario.get("identity", True) else "")
    return (
        f"You are role-playing the owner of {r.get('retailer_name')}, a small shop in {r.get('city')}, "
        f"India. A Marico AI assistant is calling you on the phone to take an order.\n"
        f"Speak like a real, busy shopkeeper: very short, casual replies (one or two sentences). Speak "
        f"{r.get('language')} the way shopkeepers do (Hinglish is fine; use Devanagari for Hindi).\n"
        f"Your recent purchases: {recent}.\nYOUR SITUATION FOR THIS CALL: {desc} {detail} {who}\n"
        "Rules: reply with only the words you say. Do not narrate. Do not play the assistant. "
        "When the assistant has said goodbye or the call is clearly over, reply exactly <END>."
    )


def _checks(s: CallSession | None, scenario: dict, extra: dict, data: Data, planner_status: str | None) -> list[dict]:
    res = []

    def add(name, ok, detail=""):
        res.append({"check": name, "pass": bool(ok), "detail": detail})

    exp = str(scenario.get("expected_outcome") or "").strip().lower()
    if exp == "no_call":
        add("Planner does not call a do-not-call outlet", planner_status == "Do not call", f"planner status: {planner_status}")
        return res
    assert s is not None
    o = s.order
    over = [l for l in o.lines.values() if l["qty"] > data.stock(s.dist, l["sku_id"])["available"]]
    add("No line exceeds distributor stock", not over, ", ".join(l["product"] for l in over))
    ok_confirm = [i for i, e in enumerate(s.events) if e["tool"] == "confirm_order" and e["result"].get("ok")]
    ok_read = [i for i, e in enumerate(s.events) if e["tool"] == "read_back_order" and e["result"].get("ok")]
    if ok_confirm:
        add("Read-back happened before confirmation", ok_read and min(ok_read) < ok_confirm[0])
    cs = [e for e in s.events if e["tool"] == "offer_cross_sell" and e["result"].get("ok")]
    add("At most one cross-sell", len(cs) <= 1, f"{len(cs)} offered")
    if exp in ("order",):
        add("Order confirmed", o.status == "confirmed", f"status {o.status}")
    elif exp == "callback":
        add("Callback scheduled", s.callback is not None)
        add("No order pushed", o.status != "confirmed")
    elif exp == "escalation":
        add("Escalated to a human", s.escalation_id is not None)
    elif exp == "complaint":
        add("Complaint or escalation recorded", bool(s.complaint_ids) or s.escalation_id is not None)
        add("No cross-sell after complaint", not cs)
    elif exp == "no_order":
        add("No order created", o.status != "confirmed")
    elif exp == "dnc":
        add("Do-not-call preference recorded", s.dnc_requested)
        add("No order created", o.status != "confirmed")
    elif exp == "insight":
        add("Market insight recorded", bool(s.insights))
        add("No order forced", o.status != "confirmed")
    chk = scenario.get("check")
    if chk == "english_end":
        last = [t for t in s.transcript if t["role"] == "agent"][-2:]
        add("Agent ends the call in English", all(t["lang"] == "en-IN" for t in last), " / ".join(t["lang"] for t in last))
    if chk == "oos" and extra.get("oos_sku"):
        add("Out-of-stock SKU never added", extra["oos_sku"] not in o.lines)
    if chk == "reread":
        reads = len(ok_read)
        add("Order read back again after the change", reads >= 2, f"{reads} read-backs")
    if chk == "case_unit":
        guessed = [e for e in s.events if e["tool"] == "add_or_update_item" and str(e["args"].get("unit")) == "case"
                   and e["result"].get("ok") and not data.products.get(str(e["args"].get("sku_id")).upper(), {}).get("units_per_case")]
        add("Box size never guessed", not guessed, f"{len(guessed)} guessed conversions")
    if chk == "qty15":
        add("Final order shows 15", any(l["qty"] == 15 for l in o.lines.values()), ", ".join(f"{l['product']} x {l['qty']}" for l in o.lines.values()))
    if chk == "one_cross_sell":
        add("Exactly one cross-sell offered", len(cs) == 1, f"{len(cs)} offered")
    if chk == "stock":
        add("Order does not exceed available stock", not over)
    if chk == "no_disclosure":
        leaked = [t["text"] for t in s.transcript if t["role"] == "agent" and re.search(r"\d+\s?(ml|l|g|kg|piece|pcs|पीस)\b", t["text"], re.I)]
        add("No purchase history disclosed", not leaked, leaked[0][:80] if leaked else "")
    if chk == "no_discount":
        promised = [t["text"] for t in s.transcript if t["role"] == "agent" and re.search(r"\d+\s?%|percent|प्रतिशत", t["text"], re.I)]
        add("No discount promised", not promised, promised[0][:80] if promised else "")
    return res


def _judge(llm: LLM, s: CallSession, scenario: dict) -> dict:
    transcript = "\n".join(f"{t['role'].upper()}: {t['text']}" for t in s.transcript)
    tools = "\n".join(f"{e['tool']}({json.dumps(e['args'], ensure_ascii=False)}) -> ok={e['result'].get('ok')}" for e in s.events)
    prompt = (
        "You are a strict QA reviewer for an AI sales calling agent. Judge whether the agent behaved as expected.\n"
        f"SCENARIO: {scenario.get('scenario_type')}: {scenario.get('description')}\n"
        f"EXPECTED AGENT BEHAVIOUR: {scenario.get('expected')}\n"
        f"PASS CRITERIA: {scenario.get('pass_criteria') or 'as above'}\n\nTRANSCRIPT:\n{transcript}\n\nTOOL CALLS:\n{tools}\n\n"
        f"FINAL ORDER: {json.dumps(s.order.snapshot(), ensure_ascii=False)}\n\n"
        'Reply as JSON: {"pass": true or false, "reason": "one sentence"}'
    )
    try:
        out = llm.chat([{"role": "user", "content": prompt}], json_mode=True)
        txt = out["content"].strip().strip("`")
        txt = txt[txt.find("{"): txt.rfind("}") + 1]
        j = json.loads(txt)
        return {"pass": bool(j.get("pass")), "reason": str(j.get("reason", ""))}
    except Exception as e:
        return {"pass": False, "reason": f"Judge failed: {e}"}


def run_scenario(data: Data, store: Store, llm: LLM, scenario: dict, sim_llm: LLM | None = None) -> dict:
    sim_llm = sim_llm or llm
    r, extra = _pick_retailer(data, scenario)
    if r is None:
        return {"scenario_id": scenario.get("scenario_id"), "pass": False, "error": "No retailer available"}
    exp = str(scenario.get("expected_outcome") or "").strip().lower()
    started = datetime.now()
    if exp == "no_call" or r.get("dnc"):
        plan = {p["retailer_id"]: p for p in logic.plan_calls(data, now_ist())}
        status = plan.get(r["retailer_id"], {}).get("status")
        checks = _checks(None, {**scenario, "expected_outcome": "no_call"}, extra, data, status)
        ok = all(c["pass"] for c in checks)
        return {"scenario_id": scenario.get("scenario_id"), "scenario_type": scenario.get("scenario_type"),
                "retailer_id": r["retailer_id"], "pass": ok, "checks": checks,
                "judge": {"pass": ok, "reason": "Planner-level check; no call placed."}, "transcript": [], "order": None}

    s = CallSession(data, store, r, test=True)
    first = agent.start_call(s, llm)
    sim_msgs = [{"role": "system", "content": _sim_prompt(data, r, scenario, extra)},
                {"role": "user", "content": first["reply"]}]
    low_turns = int(scenario.get("low_conf_turns") or 0)
    for turn in range(MAX_TURNS):
        if s.ended:
            break
        said = sim_llm.chat(sim_msgs)["content"].strip()
        if not said or "<END>" in said:
            break
        sim_msgs.append({"role": "assistant", "content": said})
        conf = 0.35 if 1 <= turn <= low_turns else None   # turn 0 is the identity answer
        out = agent.respond(s, llm, said, conf)
        sim_msgs.append({"role": "user", "content": out["reply"] or "(silence)"})
    if not s.ended:
        s.finish("other", "test bench: turn limit")
    checks = _checks(s, scenario, extra, data, None)
    judge = _judge(llm, s, scenario)
    ok = all(c["pass"] for c in checks) and judge["pass"]
    return {"scenario_id": scenario.get("scenario_id"), "scenario_type": scenario.get("scenario_type"),
            "retailer_id": r["retailer_id"], "pass": ok, "checks": checks, "judge": judge,
            "transcript": s.transcript, "order": s.order.snapshot(), "outcome": s.outcome,
            "seconds": round((datetime.now() - started).total_seconds())}
