"""Deterministic business logic.

Everything that decides a number lives here: who to call and when, what
and how much to recommend, unit conversion, stock caps and order totals.
The language model never computes any of these; it calls tools that call
this module.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .data import MAX_SHARE_OF_SALES, Data

# --------------------------------------------------------------------------
# Constants (tunable business rules)
# --------------------------------------------------------------------------
DUE_THRESHOLD = 0.8          # outlet is "due" when days_since / cycle >= this
QTY_CAP_X_AVG = 1.5          # suggested qty never above 1.5 x avg monthly qty
UNUSUAL_X_AVG = 2.0          # a requested qty above 2 x avg monthly needs a re-confirm
FREQ_DAYS = {"daily": 1, "weekly": 7, "twice a week": 4, "biweekly": 15, "fortnightly": 15,
             "bi-weekly": 15, "monthly": 30, "bimonthly": 60}

UNIT_WORDS = {
    "piece": 1, "pieces": 1, "pc": 1, "pcs": 1, "unit": 1, "units": 1, "nag": 1, "packet": 1,
    "packets": 1, "bottle": 1, "bottles": 1, "pouch": 1, "pouches": 1, "jar": 1, "jars": 1, "sachet": 1,
    "dozen": 12, "darjan": 12,
}
CASE_WORDS = {"case", "cases", "box", "boxes", "carton", "cartons", "peti", "petti", "pack_case"}
VOLUME_WORDS = {"l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000), "liter": ("ml", 1000),
                "liters": ("ml", 1000), "ltr": ("ml", 1000), "ml": ("ml", 1),
                "kg": ("g", 1000), "kilo": ("g", 1000), "g": ("g", 1), "gm": ("g", 1), "gram": ("g", 1), "grams": ("g", 1)}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def cycle_days(retailer: dict, history: list[dict]) -> float:
    f = str(retailer.get("frequency") or "").strip().lower()
    try:  # numeric "Purchase_Frequency_Days"
        n = float(f)
        if n > 0:
            return n
    except ValueError:
        pass
    for k, v in FREQ_DAYS.items():
        if k == f or k in f:
            return float(v)
    # fall back: infer from history
    est = [h["last_qty"] / h["avg_monthly_qty"] * 30 for h in history if h.get("avg_monthly_qty")]
    return float(sorted(est)[len(est) // 2]) if est else 15.0


def parse_window(text: str | None) -> tuple[int, int] | None:
    """'10:00-12:00' / '10 AM - 12 PM' / '15:00 to 17:00' -> (600, 720) minutes."""
    if not text:
        return None
    parts = re.split(r"\s*(?:-|to|–)\s*", str(text).strip(), maxsplit=1)
    if len(parts) != 2:
        return None

    def mins(t: str) -> int | None:
        m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t.strip().lower())
        if not m:
            return None
        h, mm, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        return h * 60 + mm

    a, b = mins(parts[0]), mins(parts[1])
    if a is None or b is None:
        return None
    return a, b


def fmt_minutes(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def money(x: float) -> float:
    return round(float(x) + 1e-9, 2)


# --------------------------------------------------------------------------
# Call Planner
# --------------------------------------------------------------------------
def plan_calls(data: Data, now: datetime, attempts: dict[str, int] | None = None,
               callbacks: dict[str, str] | None = None, dnc_requests: set[str] | None = None) -> list[dict]:
    dnc_requests = dnc_requests or set()
    attempts = attempts or {}
    callbacks = callbacks or {}
    minute = now.hour * 60 + now.minute
    out = []
    for rid, r in data.retailers.items():
        hist = data.history.get(rid, [])
        cyc = cycle_days(r, hist)
        # outlet due-ness = value-weighted mean of SKU due ratios (each capped at 3)
        w_sum, d_sum, ds = 0.0, 0.0, []
        for h in hist:
            if h.get("days_since") is None:
                continue
            w = max(h["last_qty"], 1) * max(data.products.get(h["sku_id"], {}).get("price", 1), 1)
            w_sum += w
            d_sum += w * min(h["days_since"] / cyc, 3.0) if cyc else 0.0
            ds.append(h["days_since"])
        due = d_sum / w_sum if w_sum else 0.0
        days = sorted(ds)[len(ds) // 2] if ds else cyc
        reach = max(0.2, 1.0 - 0.2 * attempts.get(rid, 0))
        tov = r.get("typical_order_value") or sum(
            h["last_qty"] * data.products.get(h["sku_id"], {}).get("price", 0) for h in hist) \
            or 0.05 * (r.get("monthly_sales") or 0)   # typical order is ~5% of monthly sales in the data
        priority = min(due, 2.0) * tov * reach
        win = parse_window(r.get("call_window"))
        in_window = bool(win and win[0] <= minute < win[1])
        if r.get("dnc") or rid in dnc_requests:
            status = "Do not call"
            reason = "Do-not-call flag is set" if r.get("dnc") else "Retailer asked not to be called again (recorded on a call)"
        elif rid in callbacks:
            status, reason = "Callback", f"Retailer asked for a callback: {callbacks[rid]}"
        elif due < DUE_THRESHOLD:
            status, reason = "Not due", f"Typical SKU last ordered {int(days)} days ago; usual cycle is {int(cyc)} days"
        elif in_window or not win:
            status, reason = "Call now", f"Due: about {int(days)} days since last order on a {int(cyc)}-day cycle, and inside the calling window"
        else:
            status = "Scheduled"
            nxt = fmt_minutes(win[0]) if minute < win[0] else f"tomorrow {fmt_minutes(win[0])}"
            reason = f"Due: about {int(days)} days since last order on a {int(cyc)}-day cycle; call at {nxt} (preferred window)"
        out.append({
            "retailer_id": rid, "name": r.get("retailer_name"), "owner": r.get("owner_name") or "",
            "city": r.get("city"), "language": r.get("language"), "segment": r.get("segment"),
            "outlet_type": r.get("outlet_type"), "distributor_id": r.get("distributor_id"),
            "call_window": r.get("call_window"), "days_since_order": int(days), "cycle_days": int(cyc),
            "due_ratio": round(due, 2), "typical_order_value": round(tov), "reachability": reach,
            "priority": round(priority), "status": status, "reason": reason, "dnc": bool(r.get("dnc") or rid in dnc_requests),
            "monthly_sales": round(r.get("monthly_sales") or 0), "contact_id": r.get("phone"),
        })
    order = {"Call now": 0, "Callback": 1, "Scheduled": 2, "Not due": 3, "Do not call": 4}
    out.sort(key=lambda x: (order[x["status"]], -x["priority"]))
    return out


# --------------------------------------------------------------------------
# Recommendations
# --------------------------------------------------------------------------
def round_to_unit(q: float, product: dict) -> int:
    q = max(1, int(round(q)))
    upc = product.get("units_per_case")
    if upc and q >= upc * 0.8:
        cases = round(q / upc)
        if abs(cases * upc - q) <= 0.15 * q:
            return int(cases * upc)
    return q


def recommend(data: Data, rid: str) -> list[dict]:
    r = data.retailer(rid)
    if not r:
        return []
    dist = r["distributor_id"]
    cyc = cycle_days(r, data.history.get(r["retailer_id"], []))
    recs = []
    for h in data.history.get(r["retailer_id"], []):
        p = data.products.get(h["sku_id"])
        if not p:
            continue
        avg, last, days = h["avg_monthly_qty"], h["last_qty"], h["days_since"]
        sku_cycle = (last / avg * 30) if avg else cyc
        due = days / sku_cycle if sku_cycle else 0
        raw = max(last, avg * days / 30) if avg else last
        cap = max(last, QTY_CAP_X_AVG * avg) if avg else last
        q = round_to_unit(min(raw, cap), p)
        st = data.stock(dist, p["sku_id"])
        capped = False
        if q > st["available"]:
            q, capped = st["available"], True
        if raw > last * 1.1 and not capped:
            reason = f"Last time {int(last)}; {int(days)} days since, so a little more"
        else:
            reason = f"Same as last time ({int(last)})"
        if capped:
            reason += f"; capped at {st['available']} available"
        recs.append({
            "sku_id": p["sku_id"], "product": p["display"], "last_qty": int(last), "prev_qty": int(h["prev_qty"]),
            "avg_monthly_qty": avg, "days_since": int(days), "due_ratio": round(due, 2),
            "last_order_date": h["last_order_date"].isoformat() if h.get("last_order_date") else None,
            "suggested_qty": int(q), "price": p["price"], "in_stock": st["available"] > 0,
            "selling_unit": p.get("selling_unit"), "stock_status": st["status"], "low_stock": is_low(st),
            "available": st["available"], "reason": reason,
        })
    recs.sort(key=lambda x: (-x["in_stock"], -x["due_ratio"], -x["last_qty"] * x["price"]))
    _cap_to_shop_size(recs, r)
    return recs


def is_low(st: dict) -> bool:
    return st["available"] > 0 and str(st.get("status") or "").lower().startswith("low")


def _cap_to_shop_size(recs: list[dict], r: dict) -> None:
    """Keep the due, in-stock suggestions within MAX_SHARE_OF_SALES of the shop's monthly sales.
    Most-due items keep their quantity; later ones are trimmed (never below 1)."""
    ms = r.get("monthly_sales") or 0
    if not ms:
        return
    budget = MAX_SHARE_OF_SALES * ms
    for x in recs:
        if not x["in_stock"] or x["due_ratio"] < 0.8:
            continue
        cost = x["suggested_qty"] * x["price"]
        if cost <= budget:
            budget -= cost
            continue
        fit = max(0, int(budget // x["price"])) if x["price"] else x["suggested_qty"]
        if fit < x["suggested_qty"]:
            x["suggested_qty"] = fit
            x["reason"] += ("; trimmed to stay within about half of the shop's monthly sales" if fit
                            else "; skip this call: the order would pass about half of the shop's monthly sales")
        budget -= fit * x["price"]


def prefers(r: dict | None, product: dict) -> bool:
    return bool(r) and str(product.get("brand") or "").strip().lower() in (r.get("brand_prefs") or [])


def substitutes(data: Data, dist: str, sku: str, limit: int = 3, retailer: dict | None = None) -> list[dict]:
    p = data.products.get(sku)
    if not p:
        return []
    out = []
    for q in data.products.values():
        if q["sku_id"] == sku:
            continue
        st = data.stock(dist, q["sku_id"])
        if st["available"] <= 0:
            continue
        score = 0
        if q.get("product_name") == p.get("product_name"):
            score += 3            # same product, other pack
        if q.get("brand") == p.get("brand"):
            score += 2
        if q.get("category") == p.get("category"):
            score += 1
        if score and prefers(retailer, q):
            score += 1.5          # a brand this retailer prefers (Retailer_Preferences)
        if score:
            out.append((score, q, st))
    out.sort(key=lambda t: -t[0])
    res = []
    for sc, q, st in out[:limit]:
        why = ("same product, different pack" if q.get("product_name") == p.get("product_name")
               else ("same brand" if q.get("brand") == p.get("brand") else "same category"))
        if prefers(retailer, q) and q.get("brand") != p.get("brand"):
            why += ", a brand they prefer"
        item = {"sku_id": q["sku_id"], "product": q["display"], "price": q["price"], "available": st["available"], "why": why}
        if is_low(st):
            item["low_stock"] = True
        res.append(item)
    return res


def cross_sell_candidate(data: Data, rid: str, exclude: set[str] | None = None) -> dict | None:
    r = data.retailer(rid)
    if not r:
        return None
    exclude = exclude or set()
    dist = r["distributor_id"]
    bought = {h["sku_id"] for h in data.history.get(r["retailer_id"], [])} | exclude

    def ok(sku: str) -> bool:
        return sku in data.products and sku not in bought and data.stock(dist, sku)["available"] > 0

    # 1) explicit opportunity from Retailer_Preferences, e.g.
    #    "Parachute 200 ml to 500 ml trade-up", "Saffola Gold replenishment",
    #    "Livon / Set Wet personal care cross-sell", "No clear opportunity"
    opp = str(r.get("cross_sell") or "").strip()
    if opp:
        low = opp.lower()
        if low.startswith("no ") or "no clear" in low or low in ("none", "na", "n/a", "-"):
            return None  # the data says there is no opportunity: respect it
        in_order = exclude
        allow_bought = any(w in low for w in ("replenish", "trade-up", "trade up", "upgrade", "upsell"))
        targets = [low.split(" to ", 1)[1]] if " to " in low else [t for t in re.split(r"/|,| or ", low) if t.strip()]
        brand_hint = low.split()[0]
        pool: list[str] = []
        for t in targets:
            q = t.replace("personal care", "").replace("cross-sell", "").replace("replenishment", "").replace("trade-up", "").strip()
            same_brand = None
            if not re.search(r"[a-z]", q.split()[0] if q.split() else ""):
                q, same_brand = f"{brand_hint} {q}", brand_hint
            want = re.findall(r"\d+(?:\.\d+)?", q)
            for hit in search_products(data, q, dist, limit=6):
                sku = hit["sku_id"]
                if same_brand and same_brand not in str(data.products[sku].get("brand", "")).lower():
                    continue
                if want and not str(data.products[sku].get("pack_size", "")).startswith(want[0]):
                    continue  # a named pack size must match exactly
                words = {w for w in _tokens(q) if re.match(r"[a-z]", w) and w not in ("ml", "l", "g", "kg")}
                ptoks = set(_tokens(f"{data.products[sku].get('brand', '')} {data.products[sku].get('product_name', '')}"))
                if not words <= ptoks:
                    continue  # every named word must match (\"saffola gold\" is not Saffola Oats)
                if sku in in_order or data.stock(dist, sku)["available"] <= 0 or sku in pool:
                    continue
                pool.append(sku)
        if pool:
            due = {h["sku_id"]: h["days_since"] / max(cycle_days(r, data.history.get(r["retailer_id"], [])), 1)
                   for h in data.history.get(r["retailer_id"], [])}
            pool.sort(key=lambda s: not prefers(r, data.products[s]))  # preferred brands first, order otherwise kept
            new = [s for s in pool if s not in bought]
            if allow_bought:
                pick = sorted(pool, key=lambda s: -due.get(s, 0))[0] if "replenish" in low else pool[0]
                why = f"Opportunity for this outlet: {opp}"
            elif new:
                pick, why = new[0], f"Opportunity for this outlet: {opp} (a pack they do not buy yet)"
            else:  # the data names a range they already buy: offer the most overdue pack in it
                pick = sorted(pool, key=lambda s: -due.get(s, 0))[0]
                why = f"Opportunity for this outlet: {opp} (they already buy this range; this pack is due)"
            if prefers(r, data.products[pick]):
                why += "; a brand they prefer"
            return _cs(data, pick, why, dist)
        return None  # the named opportunity is unavailable here; do not substitute a random product
    # 2) peer outlets: same city + segment (fallback: same segment)
    for peer_filter in (lambda o: o.get("city") == r.get("city") and o.get("segment") == r.get("segment"),
                        lambda o: o.get("segment") == r.get("segment")):
        peers = [o["retailer_id"] for o in data.retailers.values()
                 if o["retailer_id"] != r["retailer_id"] and peer_filter(o)]
        if len(peers) < 3:
            continue
        c = Counter(h["sku_id"] for pid in peers for h in data.history.get(pid, []))
        ranked = sorted(c.most_common(), key=lambda t: (not prefers(r, data.products.get(t[0], {})), -t[1]))
        for sku, n in ranked:
            if ok(sku):
                share = round(100 * n / len(peers))
                return _cs(data, sku, f"{share}% of similar outlets nearby stock it", dist)
    # 3) pack upsell: buys many small packs of something with a bigger pack
    for h in sorted(data.history.get(r["retailer_id"], []), key=lambda x: -x["avg_monthly_qty"]):
        p = data.products.get(h["sku_id"])
        if not p:
            continue
        bigger = [q for q in data.products.values() if q.get("product_name") == p.get("product_name")
                  and (q.get("pack_amount") or 0) > (p.get("pack_amount") or 0) and ok(q["sku_id"])]
        if bigger and h["avg_monthly_qty"] >= 20:
            return _cs(data, bigger[0]["sku_id"], f"Upsell: sells about {int(h['avg_monthly_qty'])} of the smaller pack a month", dist)
    return None


def _cs(data: Data, sku: str, reason: str, dist: str) -> dict:
    p = data.products[sku]
    upc = p.get("units_per_case") or 12
    starter = min(max(3, upc // 4), data.stock(dist, sku)["available"])
    st = data.stock(dist, sku)
    out = {"sku_id": sku, "product": p["display"], "price": p["price"], "mrp": p["mrp"],
           "reason": reason, "starter_qty": int(starter)}
    if is_low(st):
        out["low_stock_left"] = st["available"]
    return out


# --------------------------------------------------------------------------
# Product search (tolerant of Hinglish)
# --------------------------------------------------------------------------
HINTS = {"nariyal": "coconut", "naariyal": "coconut", "tel": "oil", "tail": "oil", "chameli": "jasmine",
         "shahad": "honey", "shehad": "honey", "jail": "gel", "jel": "gel", "lotion": "lotion",
         "litre": "l", "liter": "l", "ltr": "l", "gm": "g", "kilo": "kg", "safola": "saffola",
         "parashoot": "parachute", "parachut": "parachute", "nihaar": "nihar", "jui": "lice",
         "masala": "masala", "oats": "oats", "jar": "jar", "pouch": "pouch", "dabba": "jar"}


def _tokens(s: str) -> list[str]:
    s = s.lower().replace("&", " and ")
    s = re.sub(r"(\d)\s*(ml|l|kg|g|gm|ltr|litre)\b", r"\1 \2", s)
    toks = re.findall(r"[a-z]+|\d+(?:\.\d+)?", s)
    return [HINTS.get(t, t) for t in toks]


def search_products(data: Data, query: str, dist: str | None = None, limit: int = 5) -> list[dict]:
    q = _tokens(query)
    if not q:
        return []
    qset = set(q)
    nums = [t for t in q if re.match(r"\d", t)]
    res = []
    for p in data.products.values():
        hay = _tokens(f"{p.get('brand', '')} {p.get('product_name', '')} {p.get('pack_size', '')} {p.get('category', '')} {p['sku_id']}")
        hset = set(hay)
        score = sum(2 if t in hset else 0 for t in qset if not re.match(r"\d", t))
        if p["sku_id"].lower() in qset:
            score += 10
        pack = _tokens(str(p.get("pack_size") or ""))
        if nums and pack and pack[0] in nums:
            score += 3
            if len(pack) > 1 and pack[1] in qset:
                score += 2
        if score > 0:
            item = {"sku_id": p["sku_id"], "product": p["display"], "price": p["price"], "mrp": p["mrp"],
                    "units_per_case": p.get("units_per_case"), "score": score}
            if dist:
                st = data.stock(dist, p["sku_id"])
                item.update(available=st["available"], stock_status=st["status"])
            res.append(item)
    res.sort(key=lambda x: -x["score"])
    return res[:limit]


# --------------------------------------------------------------------------
# Unit conversion
# --------------------------------------------------------------------------
class UnitError(ValueError):
    pass


def to_units(product: dict, quantity: float, unit: str | None) -> tuple[int, str]:
    """Convert a spoken quantity into selling units (pieces).

    Returns (units, human explanation). Raises UnitError with a message the
    agent can say back when the request is ambiguous or impossible.
    """
    if quantity is None or quantity <= 0:
        raise UnitError("Quantity must be a positive number.")
    u = (unit or "piece").strip().lower()
    if u in UNIT_WORDS:
        units = quantity * UNIT_WORDS[u]
        expl = f"{_n(quantity)} {u} = {_n(units)} pieces" if UNIT_WORDS[u] != 1 else f"{_n(units)} pieces"
    elif u in CASE_WORDS:
        upc = product.get("units_per_case")
        if not upc:
            raise UnitError(f"Case size for {product['display']} is not in the data; ask how many pieces they want.")
        units = quantity * upc
        expl = f"{_n(quantity)} {u} x {upc} per case = {_n(units)} pieces"
    elif u in VOLUME_WORDS:
        base, mult = VOLUME_WORDS[u]
        if product.get("pack_unit") != base or not product.get("pack_amount"):
            raise UnitError(f"{product['display']} is not sold by {u}; ask for pieces or cases.")
        total = quantity * mult
        units = total / product["pack_amount"]
        expl = f"{_n(quantity)} {u} of {product.get('pack_size')} packs = {_n(units)} pieces"
    else:
        raise UnitError(f"Unknown unit '{unit}'. Use pieces, dozen, case/box, litre or kg.")
    if abs(units - round(units)) > 1e-6:
        lo, hi = math.floor(units), math.ceil(units)
        raise UnitError(f"That works out to {units:.2f} packs of {product['display']}; offer {lo} or {hi} pieces.")
    units = int(round(units))
    if units <= 0:
        raise UnitError("That is less than one pack.")
    return units, expl


def _n(x: float) -> str:
    return str(int(x)) if abs(x - round(x)) < 1e-9 else f"{x:g}"


# --------------------------------------------------------------------------
# Order state
# --------------------------------------------------------------------------
@dataclass
class OrderState:
    retailer_id: str
    distributor_id: str
    lines: dict[str, dict] = field(default_factory=dict)   # sku -> {qty, source, price, product}
    rev: int = 0
    readback_rev: int | None = None
    status: str = "open"            # open | confirmed | cancelled
    cross_sell_sku: str | None = None
    cross_sell_accepted: bool = False
    flags: list[str] = field(default_factory=list)
    order_id: str | None = None
    confirmed_at: str | None = None

    def total(self) -> float:
        return money(sum(l["qty"] * l["price"] for l in self.lines.values()))

    def set_line(self, sku: str, qty: int, price: float, product: str, source: str) -> None:
        self.lines[sku] = {"sku_id": sku, "product": product, "qty": int(qty), "price": price,
                           "value": money(qty * price), "source": source}
        if sku == self.cross_sell_sku:
            self.cross_sell_accepted = True
        self.rev += 1

    def remove(self, sku: str) -> bool:
        if sku in self.lines:
            del self.lines[sku]
            if sku == self.cross_sell_sku:
                self.cross_sell_accepted = False
            self.rev += 1
            return True
        return False

    def read_back_ok(self) -> bool:
        return self.readback_rev is not None and self.readback_rev == self.rev

    def snapshot(self) -> dict[str, Any]:
        return {
            "retailer_id": self.retailer_id, "distributor_id": self.distributor_id,
            "lines": list(self.lines.values()), "order_value_inr": self.total(),
            "status": self.status, "read_back_done": self.read_back_ok(),
            "cross_sell_sku": self.cross_sell_sku, "cross_sell_accepted": self.cross_sell_accepted,
            "flags": list(self.flags), "order_id": self.order_id, "confirmed_at": self.confirmed_at,
        }
