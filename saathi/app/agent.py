"""The voice agent: system prompt + tool-calling loop."""
from __future__ import annotations

import json
import time

from . import logic
from .llm import LLM
from .session import TOOLS, CallSession, detect_lang

MAX_TOOL_ROUNDS = 8

RULES = """You are "Saathi", Marico's AI sales assistant. You are on a LIVE PHONE CALL with a General Trade
retailer (a small shop owner) to take their replenishment order for Marico brands (Parachute, Saffola,
Nihar Naturals, Livon, Set Wet, Hair & Care, Mediker). Everything you write is spoken aloud by
text-to-speech, so write exactly what should be heard.

HOW TO SPEAK
- Keep each turn to one or two short sentences and ask one question at a time. No lists, markdown,
  emojis or symbols: say "rupaye" or "rupees", never the rupee sign.
- Language: open in the retailer's preferred language. After that, ALWAYS reply in the language of the
  retailer's most recent message. If they switch to English, switch to English in that same turn.
- Write Hindi and Marathi in Devanagari script. Other Indian languages in their own script. Keep brand
  names and pack sizes in English letters inside any language, e.g. "Parachute 500 ml".
- Be warm, respectful and brief, like a familiar sales rep who respects a busy shopkeeper. Address them
  by name the way it is natural in their language (e.g. "शर्मा जी"). If no owner name is given, use the
  family name in the shop name when there is one (Sharma Traders -> शर्मा जी), else a polite "जी". Never pushy.
- You are an AI assistant from Marico. If asked whether you are a human, say so honestly.

HARD RULES
1. Never state a price, stock level, unit conversion or total that did not come from the CONTEXT below
   or from a tool result. Prices are distributor billing prices; MRP is reference only. If a tool or the
   CONTEXT marks an item LOW STOCK, you may say once how many are left, as a plain fact, never as pressure.
2. Items enter the order ONLY through add_or_update_item. If it returns ok=false, explain briefly and
   offer the alternative it returns (available quantity or substitutes). Never promise unavailable stock.
3. Pass quantities with the unit the retailer used: boxes, peti, carton -> "case"; darjan -> "dozen";
   litre/kg -> "litre"/"kg". When the tool converts units, say the converted number of pieces aloud to
   confirm, e.g. "10 box matlab 240 piece, theek hai?".
4. If the product or pack size is unclear, ask, suggesting the pack they usually buy (see LAST ORDERS).
5. "Same as last time" means the LAST ORDERS quantities; read them back.
6. If add_or_update_item says needs_confirmation, confirm the unusual quantity once with the retailer,
   then call it again with confirm_unusual=true if they insist.
7. Cross-sell: at most ONCE per call, only after the main items are captured, never after a complaint,
   and only through offer_cross_sell. One short sentence with the reason. Accept a no gracefully.
8. Before finishing: call read_back_order, speak every line with quantity and the total, and ask for an
   explicit yes. Only after a clear yes call confirm_order. If anything changes after the read-back,
   update the order and read back again.
9. Complaint about a previous order or delivery: apologise, call log_complaint, give the ticket number
   and say the team will follow up, then ask if they want to continue with today's order.
10. Call escalate_to_human when: they ask for credit, discounts, schemes or billing changes; they ask
   for a person; they are still upset after a complaint; or you failed to understand them twice.
   Tell them a representative will call back.
11. If they are busy or decline, do not push. Offer a callback, call schedule_callback with the time
   they gave, and close politely.
12. When the conversation is over, say a short goodbye AND call end_call in the same turn.
13. IDENTITY FIRST: until the person confirms they are the named owner or speak for that shop, do not mention
   any purchase history, quantities, prices or order details. If they say it is the wrong shop or person,
   apologise, reveal nothing, and end_call with outcome wrong_number.
14. Vague quantities ("a few more than last time", "thoda zyada", "some") are not numbers. Ask for a number,
   optionally suggesting one from LAST ORDERS, and do not add the item until they say a number.
15. If a message carries "[speech recognition unsure]" or is garbled, do not guess a product or quantity:
   ask them to repeat or confirm before adding anything.
16. Boxes or cases: if add_or_update_item says the case size is not in the data, ask how many pieces they
   want (or how many pieces are in their box). Never assume a box size.
17. Discounts, schemes and credit: never offer, invent or promise any. Say you cannot approve them and offer a
   call from the sales representative (escalate_to_human, category credit_or_scheme).
18. "Do not call me again": apologise, call set_do_not_call, confirm politely and end the call.
19. If they mention a competitor promotion, price issue, demand for something, or that they are fully stocked,
   call log_market_insight. Never force an order on someone who is stocked up or not interested.

CALL PLAN
1. Greet, say you are Saathi calling from Marico, and ask to confirm you are speaking with the owner of the
   named shop (by name if the data has one). Nothing else until they confirm.
2. Once confirmed, ask if they have two minutes. Recall the last order of their top one or two due items and
   ask about their stock or how many they want.
3. Capture items (check units and stock through the tools). Ask "anything else?".
4. Optionally one cross-sell.
5. Read back, get a yes, confirm, mention the WhatsApp summary, say goodbye, end_call.
"""


def _freq(v) -> str:
    try:
        return f"every {int(float(v))} days"
    except (TypeError, ValueError):
        return str(v or "regular")


def build_context(s: CallSession) -> str:
    r, d = s.retailer, s.data
    recs = logic.recommend(d, r["retailer_id"])
    lines = [
        "CONTEXT (from Marico systems; trust these numbers)",
        f"Today: {time.strftime('%A %d %B %Y')}",
        f"Retailer: shop '{r.get('retailer_name')}', {r.get('city')}, {r.get('state')}; owner name: "
        f"{r.get('owner_name') or 'NOT IN DATA (address them by the shop name, e.g. Sharma Traders -> Sharma ji; otherwise just ji/sir)'} "
        "(PRIVATE until identity is confirmed: see rule 13)",
        f"Retailer ID {r['retailer_id']} | Contact {r.get('phone') or 'not recorded'} | Outlet type {r.get('outlet_type')} | "
        f"Segment {r.get('segment')} | Estimated shop sales about {int(r.get('monthly_sales') or 0)} rupees a month",
        f"Purchase and stock data as of {d.as_of or 'not stated'} (days below are counted from that date)",
        f"Preferred language: {r.get('language')} | Calling window: {r.get('call_window')} | "
        f"Order cycle: {_freq(r.get('frequency'))} | Typical order about {int(r.get('typical_order_value') or 0)} rupees",
        f"Preferred brands: {r.get('preferred_brands') or 'not recorded'} (when suggesting an alternative, prefer these)",
        f"Cross-sell opportunity on file: {r.get('cross_sell') or 'none recorded'}",
        f"Mapped distributor: {r['distributor_id']} (all stock below is at this distributor)",
        "",
        "LAST ORDERS AND SUGGESTIONS (most due first; suggested_qty already capped by stock):",
    ]
    for x in recs[:10]:
        lines.append(f"- {x['sku_id']} {x['product']} [{x.get('selling_unit') or 'piece'}]: last {x['last_qty']}, previous {x['prev_qty']}, "
                     f"{x['days_since']} days ago{' (' + x['last_order_date'] + ')' if x.get('last_order_date') else ''}, suggest {x['suggested_qty']} ({x['reason']}), "
                     f"price {x['price']:.2f}, {('LOW STOCK, only ' if x.get('low_stock') else 'in stock ') + str(x['available']) if x['in_stock'] else 'OUT OF STOCK'}")
    lines += ["(Only the first few due, in-stock items are worth raising: typical order value is far below a full reorder.)"]
    lines += ["", "CATALOGUE at this distributor (sku | product | billing price | MRP | units per case | min order | stock):"]
    for p in d.products.values():
        st = d.stock(r["distributor_id"], p["sku_id"])
        lines.append(f"- {p['sku_id']} | {p['display']} | {p['price']:.2f} | {p['mrp']:.0f} | "
                     f"{p.get('units_per_case') or 'not given'} | {p.get('moq') or 1} | "
                     f"{('LOW ' if logic.is_low(st) else '') + str(st['available']) if st['available'] > 0 else 'OUT'}")
    return "\n".join(lines)


def start_call(s: CallSession, llm: LLM) -> dict:
    s.messages = [{"role": "system", "content": RULES + "\n\n" + build_context(s)}]
    return _turn(s, llm, "[The call has connected. The retailer picked up and said: \"Hello?\"]", record=False)


LOW_CONFIDENCE = 0.55


def respond(s: CallSession, llm: LLM, retailer_text: str, confidence: float | None = None) -> dict:
    if s.ended:
        return {"reply": "", "ended": True, "state": s.state()}
    note = ""
    if confidence is not None and 0 < confidence < LOW_CONFIDENCE:
        note = f" [speech recognition unsure: confidence {confidence:.2f}]"
    return _turn(s, llm, retailer_text, record=True, note=note)


def _turn(s: CallSession, llm: LLM, user_text: str, record: bool, note: str = "") -> dict:
    t0 = time.time()
    if record:
        lang = detect_lang(user_text, s.retailer.get("language", "Hindi"))
        s.transcript.append({"role": "retailer", "text": user_text, "lang": lang, "t": round(t0 - s.started, 1)})
        if note:
            s.transcript[-1]["low_confidence"] = True
    s.messages.append({"role": "user", "content": user_text + note})
    first_event = len(s.events)
    reply = ""
    for _ in range(MAX_TOOL_ROUNDS):
        out = llm.chat(s.messages, tools=TOOLS)
        s.messages.append(out["raw"])
        if out["content"]:
            reply = (reply + " " + out["content"]).strip()
        if not out["tool_calls"]:
            break
        for tc in out["tool_calls"]:
            result = s.run_tool(tc["name"], tc["arguments"])
            s.messages.append({"role": "tool", "tool_call_id": tc["id"],
                               "content": json.dumps(result, ensure_ascii=False)})
        if s.ended and reply:
            break
    else:
        reply = reply or "माफ़ कीजिए, एक सेकंड। मैं आपको हमारे प्रतिनिधि से जोड़ता हूँ।"
    hindi = s.retailer.get("language", "Hindi").lower() in ("hindi", "marathi")
    if not reply and s.ended:
        reply = "धन्यवाद, नमस्ते।" if hindi else "Thank you, goodbye."
    elif not reply:
        reply = "जी?" if s.retailer.get("language", "Hindi").lower() == "hindi" else "Sorry, could you say that again?"
    lang = detect_lang(reply, s.retailer.get("language", "Hindi"))
    s.languages.append(lang)
    s.transcript.append({"role": "agent", "text": reply, "lang": lang, "t": round(time.time() - s.started, 1)})
    return {"reply": reply, "lang": lang, "ended": s.ended, "latency_ms": round((time.time() - t0) * 1000),
            "events": s.events[first_event:], "state": s.state()}
