"""A live call: its order state, transcript, and the tools the agent may call.

Every tool returns a plain dict. Errors come back as {"ok": False, "error": ...}
so the model can say something sensible instead of crashing the call.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable
from datetime import timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

from . import config, logic
from .data import MAX_SHARE_OF_SALES, Data
from .store import Store

try:
    IST = ZoneInfo(config.TIMEZONE)  # Windows needs the tzdata package for this
except Exception:
    IST = timezone(timedelta(hours=5, minutes=30), "IST")

# ------------------------------------------------------------------ helpers
SCRIPT_LANG = [  # (unicode range start, end, BCP-47)
    (0x0900, 0x097F, "hi-IN"), (0x0980, 0x09FF, "bn-IN"), (0x0A00, 0x0A7F, "pa-IN"),
    (0x0A80, 0x0AFF, "gu-IN"), (0x0B80, 0x0BFF, "ta-IN"), (0x0C00, 0x0C7F, "te-IN"),
    (0x0C80, 0x0CFF, "kn-IN"), (0x0D00, 0x0D7F, "ml-IN"),
]
LANG_CODE = {"hindi": "hi-IN", "english": "en-IN", "marathi": "mr-IN", "gujarati": "gu-IN", "tamil": "ta-IN",
             "telugu": "te-IN", "kannada": "kn-IN", "bengali": "bn-IN", "assamese": "bn-IN",
             "malayalam": "ml-IN", "punjabi": "pa-IN", "odia": "or-IN"}


def detect_lang(text: str, preferred: str = "Hindi") -> str:
    counts: dict[str, int] = {}
    latin = 0
    for ch in text:
        o = ord(ch)
        if ch.isascii() and ch.isalpha():
            latin += 1
            continue
        for a, b, code in SCRIPT_LANG:
            if a <= o <= b:
                counts[code] = counts.get(code, 0) + 1
                break
    if counts:
        code = max(counts, key=counts.get)
        if code == "hi-IN" and preferred.lower() == "marathi":
            return "mr-IN"
        return code
    return "en-IN" if latin else LANG_CODE.get(preferred.lower(), "hi-IN")


def now_ist() -> datetime:
    return datetime.now(IST)


# ------------------------------------------------------------------ tool schemas
def _fn(name: str, desc: str, props: dict, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": required or []}}}


TOOLS = [
    _fn("search_products", "Find catalogue SKUs matching what the retailer said (brand, product, pack size). "
        "Use when the product or pack is unclear. Returns stock at this retailer's distributor.",
        {"query": {"type": "string", "description": "e.g. 'Parachute 500 ml', 'saffola gold', 'nariyal tel'"}}, ["query"]),
    _fn("check_stock", "Check live stock of one SKU at this retailer's mapped distributor. Returns substitutes if low or out.",
        {"sku_id": {"type": "string"}}, ["sku_id"]),
    _fn("add_or_update_item", "Add an item to the order, or set a new quantity for an item already in it. "
        "Pass the quantity and unit exactly as the retailer said them; the system converts to pieces and checks stock.",
        {"sku_id": {"type": "string"},
         "quantity": {"type": "number", "description": "number the retailer said, e.g. 10, 2, 0.5"},
         "unit": {"type": "string", "enum": ["piece", "dozen", "case", "litre", "ml", "kg", "g"],
                  "description": "case = box / peti / carton; dozen = darjan"},
         "source": {"type": "string", "enum": ["retailer", "recommended", "repeat_last_order", "cross_sell", "substitute"]},
         "confirm_unusual": {"type": "boolean", "description": "true only after the retailer re-confirmed an unusually large quantity"}},
        ["sku_id", "quantity", "unit", "source"]),
    _fn("remove_item", "Remove an item from the order.", {"sku_id": {"type": "string"}}, ["sku_id"]),
    _fn("offer_cross_sell", "Get the single best cross-sell suggestion for this outlet. Allowed once per call, "
        "only after the main items are captured and never after a complaint.", {}),
    _fn("read_back_order", "Get the full current order for reading back to the retailer. Must be called (and the "
        "order spoken) before confirm_order, and again after any change.", {}),
    _fn("confirm_order", "Finalise the order after the retailer explicitly said yes to the read-back.", {}),
    _fn("schedule_callback", "Book a callback when the retailer is busy or asks to be called later.",
        {"when": {"type": "string", "description": "time in the retailer's words, e.g. 'today after 5 pm', 'tomorrow morning'"},
         "reason": {"type": "string"}}, ["when"]),
    _fn("log_complaint", "Log a complaint about a previous order or delivery and get a ticket number.",
        {"category": {"type": "string", "enum": ["wrong_item", "short_supply", "damaged", "late_delivery", "billing", "quality", "other"]},
         "details": {"type": "string"}}, ["category", "details"]),
    _fn("escalate_to_human", "Hand the retailer over to a human sales representative with the call context.",
        {"reason": {"type": "string"},
         "category": {"type": "string", "enum": ["asked_for_human", "credit_or_scheme", "billing_dispute", "angry_customer",
                                                  "not_understood", "unusual_order", "other"]}}, ["reason", "category"]),
    _fn("set_do_not_call", "Record that the retailer does not want to be called again. Use when they ask not to be called.",
        {"reason": {"type": "string"}}, ["reason"]),
    _fn("log_market_insight", "Record useful market information the retailer mentions, such as a competitor promotion, "
        "a price complaint, demand for a product, or that they are fully stocked.",
        {"category": {"type": "string", "enum": ["competitor_promotion", "pricing", "demand_signal", "fully_stocked", "other"]},
         "details": {"type": "string"}}, ["category", "details"]),
    _fn("end_call", "End the call after saying goodbye.",
        {"outcome": {"type": "string", "enum": ["order", "callback", "refused", "escalated", "complaint_only", "wrong_number",
                                                 "do_not_call", "no_order_insight", "other"]},
         "note": {"type": "string"}}, ["outcome"]),
]


@dataclass
class CallSession:
    data: Data
    store: Store
    retailer: dict
    test: bool = False
    id: str = field(default_factory=lambda: "CALL-" + uuid.uuid4().hex[:6])
    messages: list[dict] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    ended: bool = False
    outcome: str | None = None
    started: float = field(default_factory=time.time)
    complaint_ids: list[str] = field(default_factory=list)
    escalation_id: str | None = None
    callback: dict | None = None
    languages: list[str] = field(default_factory=list)
    dnc_requested: bool = False
    insights: list[str] = field(default_factory=list)
    order: logic.OrderState = field(init=False)

    def __post_init__(self):
        self.order = logic.OrderState(self.retailer["retailer_id"], self.retailer["distributor_id"])

    # ------------------------------------------------------------ dispatch
    def run_tool(self, name: str, args: dict) -> dict:
        fn: Callable[..., dict] | None = getattr(self, f"t_{name}", None)
        if fn is None:
            result = {"ok": False, "error": f"Unknown tool {name}"}
        else:
            try:
                result = fn(**(args or {}))
            except TypeError as e:
                result = {"ok": False, "error": f"Bad arguments: {e}"}
            except Exception as e:  # never let a tool crash the call
                result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        self.events.append({"t": round(time.time() - self.started, 1), "tool": name, "args": args, "result": result})
        return result

    @property
    def dist(self) -> str:
        return self.retailer["distributor_id"]

    def _product(self, sku_id: str) -> dict | None:
        return self.data.products.get(str(sku_id).strip().upper())

    def _hist(self, sku_id: str) -> dict | None:
        for h in self.data.history.get(self.retailer["retailer_id"], []):
            if h["sku_id"] == sku_id:
                return h
        return None

    def _unmet(self, sku: str, qty: int, reason: str) -> None:
        self.store.add("unmet_demand", {"call_id": self.id, "retailer_id": self.retailer["retailer_id"],
                                        "distributor_id": self.dist, "sku_id": sku, "qty_requested": qty,
                                        "reason": reason, "at": now_ist().isoformat(timespec="seconds"),
                                        "test": self.test})

    # ------------------------------------------------------------ tools
    def t_search_products(self, query: str) -> dict:
        hits = logic.search_products(self.data, query, self.dist)
        return {"ok": True, "matches": hits} if hits else {"ok": False, "error": "No matching product in catalogue."}

    def t_check_stock(self, sku_id: str) -> dict:
        p = self._product(sku_id)
        if not p:
            return {"ok": False, "error": f"Unknown SKU {sku_id}"}
        st = self.data.stock(self.dist, p["sku_id"])
        res = {"ok": True, "sku_id": p["sku_id"], "product": p["display"], "available": st["available"],
               "status": st["status"], "price": p["price"], "mrp": p["mrp"], "stock_as_of": st["updated"]}
        if st["available"] <= 0:
            res["substitutes"] = logic.substitutes(self.data, self.dist, p["sku_id"], retailer=self.retailer)
            self._unmet(p["sku_id"], 0, "asked about out-of-stock SKU")
        elif logic.is_low(st):
            res["low_stock_note"] = (f"Low stock: only {st['available']} left at the distributor. Mention it once as a fact "
                                     "so they can decide; never use it to pressure.")
            res["substitutes"] = logic.substitutes(self.data, self.dist, p["sku_id"], retailer=self.retailer)
        return res

    def t_add_or_update_item(self, sku_id: str, quantity: float, unit: str = "piece",
                             source: str = "retailer", confirm_unusual: bool = False) -> dict:
        if self.order.status != "open":
            return {"ok": False, "error": "Order already confirmed. Start a new order only if the retailer asks."}
        p = self._product(sku_id)
        if not p:
            return {"ok": False, "error": f"Unknown SKU {sku_id}. Use search_products."}
        try:
            units, expl = logic.to_units(p, float(quantity), unit)
        except logic.UnitError as e:
            return {"ok": False, "error": str(e), "units_per_case": p.get("units_per_case"), "pack": p.get("pack_size")}
        moq = int(p.get("moq") or 1)
        if units < moq:
            return {"ok": False, "error": f"Minimum order for {p['display']} is {moq} units; requested {units}.",
                    "moq": moq}
        st = self.data.stock(self.dist, p["sku_id"])
        if st["available"] <= 0:
            self._unmet(p["sku_id"], units, "out of stock")
            return {"ok": False, "error": f"{p['display']} is out of stock at the retailer's distributor.",
                    "available": 0, "substitutes": logic.substitutes(self.data, self.dist, p["sku_id"], retailer=self.retailer)}
        if units > st["available"]:
            self._unmet(p["sku_id"], units - st["available"], "requested above stock")
            return {"ok": False, "error": f"Only {st['available']} pieces of {p['display']} available; requested {units}.",
                    "requested_units": units, "available": st["available"], "conversion": expl,
                    "substitutes": logic.substitutes(self.data, self.dist, p["sku_id"], retailer=self.retailer)}
        h = self._hist(p["sku_id"])
        if h and h["avg_monthly_qty"] and units > logic.UNUSUAL_X_AVG * h["avg_monthly_qty"] and units > 12:
            if not confirm_unusual:
                return {"ok": False, "needs_confirmation": True,
                        "error": (f"{units} pieces is unusually high (usual is about {int(h['avg_monthly_qty'])} a month). "
                                  "Confirm once with the retailer, then call again with confirm_unusual=true."),
                        "requested_units": units, "conversion": expl}
            flag = f"unusual_quantity:{p['sku_id']}"
            if flag not in self.order.flags:
                self.order.flags.append(flag)
        # whole-order size vs the shop's estimated monthly sales (Retailer_Master)
        ms = self.retailer.get("monthly_sales") or 0
        new_total = self.order.total() - self.order.lines.get(p["sku_id"], {}).get("value", 0) + units * p["price"]
        if ms and new_total > MAX_SHARE_OF_SALES * ms:
            if not confirm_unusual:
                return {"ok": False, "needs_confirmation": True,
                        "error": (f"This would make the order about {int(new_total)} rupees, more than half of the shop's "
                                  f"estimated monthly sales (about {int(ms)} rupees). Confirm once with the retailer, "
                                  "then call again with confirm_unusual=true."),
                        "requested_units": units, "conversion": expl}
            if "large_vs_shop_size" not in self.order.flags:
                self.order.flags.append("large_vs_shop_size")
        existed = p["sku_id"] in self.order.lines
        self.order.set_line(p["sku_id"], units, p["price"], p["display"], source)
        res = {"ok": True, "action": "updated" if existed else "added", "sku_id": p["sku_id"], "product": p["display"],
               "units": units, "conversion": expl, "line_value_inr": self.order.lines[p["sku_id"]]["value"],
               "order_total_inr": self.order.total(), "read_back_needed": True,
               "say_conversion": unit not in ("piece",)}
        if logic.is_low(st):
            res["low_stock_note"] = f"Only {st['available']} were in stock at the distributor; this order takes {units}."
        return res

    def t_remove_item(self, sku_id: str) -> dict:
        sku = str(sku_id).strip().upper()
        if self.order.status != "open":
            return {"ok": False, "error": "Order already confirmed."}
        if self.order.remove(sku):
            return {"ok": True, "removed": sku, "order_total_inr": self.order.total(), "read_back_needed": True}
        return {"ok": False, "error": f"{sku} is not in the order."}

    def t_offer_cross_sell(self) -> dict:
        if self.order.cross_sell_sku:
            return {"ok": False, "error": "Cross-sell already offered in this call. Do not offer another."}
        if self.complaint_ids:
            return {"ok": False, "error": "Skip cross-sell: the retailer raised a complaint in this call."}
        if not self.order.lines:
            return {"ok": False, "error": "Capture the main order first."}
        c = logic.cross_sell_candidate(self.data, self.retailer["retailer_id"], set(self.order.lines))
        if not c:
            return {"ok": False, "error": "No suitable in-stock cross-sell for this outlet. Move to read-back."}
        self.order.cross_sell_sku = c["sku_id"]
        return {"ok": True, **c, "instruction": "Offer it once in one short sentence with the reason. Accept a no gracefully."}

    def t_read_back_order(self) -> dict:
        if not self.order.lines:
            return {"ok": False, "error": "The order is empty."}
        self.order.readback_rev = self.order.rev
        return {"ok": True, "lines": [{"product": l["product"], "qty_pieces": l["qty"], "value_inr": l["value"]}
                                      for l in self.order.lines.values()],
                "order_total_inr": self.order.total(),
                "instruction": "Speak every line and the total, then ask for a clear yes to place the order."}

    def t_confirm_order(self) -> dict:
        if self.order.status == "confirmed":
            return {"ok": True, "order_id": self.order.order_id, "note": "Already confirmed."}
        if not self.order.lines:
            return {"ok": False, "error": "The order is empty."}
        if not self.order.read_back_ok():
            return {"ok": False, "error": "The order changed or was not read back. Call read_back_order, speak it, and get a yes first."}
        # final stock re-check: the snapshot could have moved during the call
        for l in self.order.lines.values():
            if l["qty"] > self.data.stock(self.dist, l["sku_id"])["available"]:
                return {"ok": False, "error": f"Stock changed for {l['product']}; re-check before confirming."}
        now = now_ist()
        o = self.order
        o.order_id = f"ORD-{now:%Y%m%d}-{self.retailer['retailer_id']}-{self.id[-4:].upper()}"
        o.status = "confirmed"
        o.confirmed_at = now.isoformat(timespec="seconds")
        record = {
            "order_id": o.order_id, "call_id": self.id, "retailer_id": self.retailer["retailer_id"],
            "retailer_name": self.retailer.get("retailer_name"), "distributor_id": self.dist,
            "language": (self.languages or ["hi-IN"])[-1],
            "lines": [{"sku_id": l["sku_id"], "product": l["product"], "qty_units": l["qty"],
                       "unit_price_inr": l["price"], "line_value_inr": l["value"], "source": l["source"]}
                      for l in o.lines.values()],
            "order_value_inr": o.total(), "confirmation_status": "confirmed", "confirmed_at": o.confirmed_at,
            "read_back_done": True, "flags": list(o.flags),
            "requires_review": any(f.startswith("unusual_quantity") or f == "large_vs_shop_size" for f in o.flags),
            "contact_id": self.retailer.get("phone"), "data_as_of": self.data.as_of,
            "test": self.test,
        }
        self.store.add("orders", record)
        return {"ok": True, "order_id": o.order_id, "order_value_inr": o.total(),
                "whatsapp_summary_sent": True, "instruction": "Thank the retailer, mention the WhatsApp summary, say goodbye and end_call."}

    def t_schedule_callback(self, when: str, reason: str = "") -> dict:
        self.callback = {"id": self.store.next_id("callbacks", "CB-"), "call_id": self.id,
                         "retailer_id": self.retailer["retailer_id"], "when": when, "reason": reason,
                         "preferred_window": self.retailer.get("call_window"), "contact_id": self.retailer.get("phone"),
                         "created_at": now_ist().isoformat(timespec="seconds"), "test": self.test}
        self.store.add("callbacks", self.callback)
        return {"ok": True, "callback_id": self.callback["id"], "when": when}

    def t_log_complaint(self, category: str, details: str) -> dict:
        tid = self.store.next_id("tickets", "TKT-")
        self.store.add("tickets", {"id": tid, "type": "complaint", "category": category, "details": details,
                                   "call_id": self.id, "retailer_id": self.retailer["retailer_id"],
                                   "distributor_id": self.dist, "status": "open",
                                   "created_at": now_ist().isoformat(timespec="seconds"), "test": self.test})
        self.complaint_ids.append(tid)
        return {"ok": True, "ticket_id": tid, "follow_up": "A Marico team member will call back within 24 hours.",
                "instruction": "Apologise, give the ticket number, then ask if they want to continue with today's order."}

    def t_escalate_to_human(self, reason: str, category: str = "other") -> dict:
        tid = self.store.next_id("tickets", "TKT-")
        self.store.add("tickets", {"id": tid, "type": "escalation", "category": category, "details": reason,
                                   "call_id": self.id, "retailer_id": self.retailer["retailer_id"],
                                   "distributor_id": self.dist, "status": "open",
                                   "order_state": self.order.snapshot(),
                                   "transcript": list(self.transcript[-12:]),
                                   "created_at": now_ist().isoformat(timespec="seconds"), "test": self.test})
        self.escalation_id = tid
        return {"ok": True, "ticket_id": tid, "handover": "A sales representative will call back shortly with full context."}

    def t_set_do_not_call(self, reason: str = "") -> dict:
        self.dnc_requested = True
        self.store.add("dnc_requests", {"call_id": self.id, "retailer_id": self.retailer["retailer_id"], "reason": reason,
                                        "created_at": now_ist().isoformat(timespec="seconds"), "test": self.test})
        return {"ok": True, "recorded": True, "instruction": "Confirm politely that they will not be called again, then end_call."}

    def t_log_market_insight(self, category: str, details: str) -> dict:
        self.insights.append(category)
        self.store.add("insights", {"call_id": self.id, "retailer_id": self.retailer["retailer_id"],
                                    "distributor_id": self.dist, "category": category, "details": details,
                                    "created_at": now_ist().isoformat(timespec="seconds"), "test": self.test})
        return {"ok": True, "recorded": True}

    def t_end_call(self, outcome: str = "other", note: str = "") -> dict:
        self.finish(outcome, note)
        return {"ok": True, "ended": True}

    # ------------------------------------------------------------ lifecycle
    def finish(self, outcome: str | None = None, note: str = "") -> None:
        if self.ended:
            return
        self.ended = True
        if self.order.status == "confirmed":
            outcome = "order"
        elif outcome == "order":  # model claimed an order but none was confirmed
            outcome = "escalated" if self.escalation_id else ("callback" if self.callback else "no_order")
        self.outcome = outcome or "other"
        self.store.add("calls", {
            "call_id": self.id, "retailer_id": self.retailer["retailer_id"], "outcome": self.outcome, "note": note,
            "order_id": self.order.order_id, "order_value_inr": self.order.total() if self.order.order_id else 0,
            "languages": sorted(set(self.languages)), "turns": sum(1 for t in self.transcript if t["role"] == "retailer"),
            "duration_s": round(time.time() - self.started),
            "cross_sell_offered": bool(self.order.cross_sell_sku), "cross_sell_accepted": self.order.cross_sell_accepted,
            "complaints": list(self.complaint_ids), "escalation": self.escalation_id,
            "callback": self.callback["id"] if self.callback else None,
            "dnc_requested": self.dnc_requested, "insights": list(self.insights),
            "ended_at": now_ist().isoformat(timespec="seconds"), "test": self.test,
        })

    def state(self) -> dict[str, Any]:
        return {"call_id": self.id, "retailer_id": self.retailer["retailer_id"], "ended": self.ended,
                "outcome": self.outcome, "order": self.order.snapshot(), "transcript": self.transcript,
                "events": self.events[-40:], "callback": self.callback, "complaints": self.complaint_ids,
                "escalation": self.escalation_id, "dnc_requested": self.dnc_requested,
                "insights": list(self.insights), "whatsapp": whatsapp_text(self) if self.order.order_id else None,
                "duration_s": round(time.time() - self.started)}


def whatsapp_text(s: CallSession) -> str:
    o = s.order
    hindi = any(l.startswith(("hi", "mr")) for l in s.languages[-1:]) or (
        not s.languages and s.retailer.get("language", "").lower() in ("hindi", "marathi"))
    lines = "\n".join(f"• {l['product']} × {l['qty']} = ₹{l['value']:,.0f}" for l in o.lines.values())
    if hindi:
        return (f"नमस्ते {s.retailer.get('owner_name') or s.retailer.get('retailer_name', '')} जी 🙏\nआपका Marico ऑर्डर कन्फर्म हो गया है।\n"
                f"ऑर्डर: {o.order_id}\n{lines}\nकुल: ₹{o.total():,.0f}\n"
                f"डिलीवरी आपके डिस्ट्रीब्यूटर ({s.dist}) से होगी। कोई गलती हो तो इस मैसेज का जवाब दें।")
    return (f"Hello {s.retailer.get('owner_name') or s.retailer.get('retailer_name', '')} 🙏\nYour Marico order is confirmed.\nOrder: {o.order_id}\n"
            f"{lines}\nTotal: ₹{o.total():,.0f}\nDelivery from your distributor ({s.dist}). Reply to this message to correct anything.")
