"""Workbook loader.

Reads the challenge workbook (synthetic or official) into plain Python
dicts. Column names are matched flexibly, because the official workbook may
spell them differently ("Retailer ID", "retailer_id", "RetailerID" ...).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

# canonical column -> accepted aliases (compared after normalising)
ALIASES: dict[str, list[str]] = {
    # ids
    "retailer_id": ["retailer_id", "retailerid", "outlet_id", "retailer_code", "outlet_code"],
    "sku_id": ["sku_id", "skuid", "sku", "sku_code", "product_id", "product_code"],
    "distributor_id": ["distributor_id", "distributorid", "distributor_code", "distributor", "mapped_distributor"],
    # retailer master
    "retailer_name": ["retailer_name", "outlet_name", "shop_name", "store_name"],
    "owner_name": ["owner_name", "contact_name", "retailer_contact", "contact_person", "proprietor"],
    "city": ["city", "town"],
    "state": ["state"],
    "language": ["preferred_language", "language", "lang"],
    "outlet_type": ["outlet_type", "channel", "store_type"],
    "segment": ["segment", "retailer_segment", "class", "outlet_class"],
    "phone": ["synthetic_contact_id", "contact_number", "phone", "mobile", "synthetic_contact", "contact_id", "phone_number"],
    # product master
    "brand": ["brand"],
    "product_name": ["product_name", "product", "sku_name", "description"],
    "pack_size": ["pack_size", "pack", "size"],
    "category": ["category"],
    "mrp": ["mrp_inr", "mrp"],
    "price": ["distributor_billing_price_inr", "billing_price_inr", "billing_price", "dbp", "distributor_price"],
    "selling_unit": ["selling_unit", "unit", "uom"],
    "units_per_case": ["units_per_case", "case_size", "pack_per_case", "units_per_box", "case_qty", "pcs_per_case"],
    # purchase history
    "last_qty": ["last_order_qty", "last_order_quantity", "last_order_quantity_units", "last_qty"],
    "prev_qty": ["previous_order_qty", "previous_order_quantity", "previous_order_quantity_units", "prev_order_qty", "prev_qty"],
    "avg_monthly_qty": ["avg_monthly_qty", "average_monthly_qty", "avg_monthly_quantity", "average_monthly_quantity",
                        "average_monthly_quantity_units"],
    "days_since": ["days_since_last_order", "days_since_last_purchase", "days_since"],
    "last_order_date": ["last_order_date", "last_purchase_date", "order_date"],
    "moq": ["moq_units", "moq", "minimum_order_quantity", "min_order_qty"],
    "monthly_sales": ["estimated_monthly_sales_inr", "monthly_sales_inr", "monthly_sales"],
    # inventory
    "stock": ["available_stock_units", "available_stock", "stock_units", "stock"],
    "stock_status": ["stock_status", "status"],
    "stock_updated": ["last_updated", "update_date", "updated_on", "snapshot_date"],
    # preferences
    "call_window": ["preferred_calling_window", "preferred_call_window", "calling_window", "call_window"],
    "preferred_brands": ["preferred_brands", "brands"],
    "frequency": ["purchase_frequency", "purchase_frequency_days", "frequency_days", "order_frequency", "frequency"],
    "typical_order_value": ["typical_order_value_inr", "typical_order_value", "avg_order_value"],
    "cross_sell": ["cross_sell_opportunity", "cross_sell", "cross_sell_sku", "cross_sell_product"],
    "dnc": ["do_not_call", "do_not_call_flag", "dnc", "dnc_flag"],
    # scenarios
    "scenario_id": ["scenario_id", "id"],
    "scenario_type": ["scenario_type", "scenario", "scenario_name", "type"],
    "description": ["scenario_description", "retailer_statement_or_setup", "retailer_statement", "setup", "description",
                    "retailer_behaviour", "retailer_behavior", "situation"],
    "expected": ["expected_agent_behaviour", "expected_agent_behavior", "expected_behaviour", "expected_behavior", "expected_response"],
    "expected_outcome": ["expected_outcome", "outcome"],
    "pass_criteria": ["pass_criteria", "success_criteria", "acceptance_criteria"],
}

SHEETS = {
    "retailers": ["retailer_master", "retailers"],
    "products": ["product_master", "products", "sku_master"],
    "history": ["purchase_history", "history", "sales_history"],
    "inventory": ["distributor_inventory", "inventory", "stock"],
    "preferences": ["retailer_preferences", "preferences"],
    "scenarios": ["call_scenarios", "scenarios"],
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s).strip().lower()).strip("_")


def _rename(df: pd.DataFrame) -> pd.DataFrame:
    lookup = {_norm(c): c for c in df.columns}
    mapping = {}
    for canon, options in ALIASES.items():
        for opt in options:
            if opt in lookup and lookup[opt] not in mapping:
                mapping[lookup[opt]] = canon
                break
    return df.rename(columns=mapping)


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    if hasattr(v, "item"):
        return v.item()
    return v


def _records(df: pd.DataFrame) -> list[dict]:
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict("records")]


def _yes(v: Any) -> bool:
    return str(v).strip().lower() in {"yes", "y", "true", "1", "dnc"}


def _num(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        return float(str(v).replace(",", "").replace("₹", "").strip())
    except ValueError:
        return default


PACK_RE = re.compile(r"([\d.]+)\s*(ml|l|ltr|litre|liter|g|gm|kg)\b", re.I)


def parse_pack(pack: str | None) -> tuple[float | None, str | None]:
    """'500 ml' -> (500, 'ml'); '1 L' -> (1000, 'ml'); '1 kg' -> (1000, 'g')."""
    if not pack:
        return None, None
    m = PACK_RE.search(str(pack))
    if not m:
        return None, None
    qty, unit = float(m.group(1)), m.group(2).lower()
    if unit in {"l", "ltr", "litre", "liter"}:
        return qty * 1000, "ml"
    if unit == "ml":
        return qty, "ml"
    if unit == "kg":
        return qty * 1000, "g"
    return qty, "g"


@dataclass
class Data:
    retailers: dict[str, dict] = field(default_factory=dict)
    products: dict[str, dict] = field(default_factory=dict)
    history: dict[str, list[dict]] = field(default_factory=dict)          # retailer_id -> rows
    inventory: dict[tuple[str, str], dict] = field(default_factory=dict)  # (distributor, sku) -> row
    scenarios: list[dict] = field(default_factory=list)
    source: str = ""
    warnings: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    readme: dict[str, str] = field(default_factory=dict)   # README sheet: rule name -> text
    data_as_of: str | None = None   # snapshot date implied by Order_Date + Days_Since_Last_Order
    as_of: str | None = None        # date the planner counts days from (data_as_of unless overridden)

    # ---- convenience
    def retailer(self, rid: str) -> dict | None:
        return self.retailers.get(str(rid).strip().upper())

    def stock(self, distributor_id: str, sku_id: str) -> dict:
        row = self.inventory.get((distributor_id, sku_id))
        if not row:
            return {"available": 0, "status": "Not stocked", "updated": None}
        qty = int(_num(row.get("stock")))
        status = row.get("stock_status") or ("Out of Stock" if qty <= 0 else "In Stock")
        if qty <= 0:
            status = "Out of Stock"
        return {"available": max(qty, 0), "status": status, "updated": row.get("stock_updated")}


def _classify(cols: set[str]) -> str | None:
    if "scenario_id" in cols and ({"expected", "description", "pass_criteria"} & cols):
        return "scenarios"
    if {"distributor_id", "sku_id", "stock"} <= cols:
        return "inventory"
    if {"retailer_id", "sku_id"} <= cols and ({"last_qty", "avg_monthly_qty", "days_since"} & cols):
        return "history"
    if "sku_id" in cols and "retailer_id" not in cols and ({"product_name", "price", "mrp", "pack_size"} & cols):
        return "products"
    if "retailer_id" in cols and "sku_id" not in cols:
        if "distributor_id" in cols or "retailer_name" in cols:
            return "retailers"
        if {"call_window", "dnc", "cross_sell", "frequency", "preferred_brands"} & cols:
            return "preferences"
    return None


def _readme(df: pd.DataFrame) -> dict[str, str]:
    """README sheet as rule name -> text (two columns: label, text)."""
    out: dict[str, str] = {}
    if df is None or df.shape[1] < 2:
        return out
    for a, b in df.iloc[:, :2].itertuples(index=False):
        a, b = _clean(a), _clean(b)
        if a and b and not str(b).startswith("Unnamed"):
            out[str(a).rstrip(":")] = str(b)
    return out


def load(path: str | Path, as_of: str | None = None) -> Data:
    """Load the workbook. as_of: None/"data" = count days from the data's own snapshot date;
    "today" = count days from today's date; "YYYY-MM-DD" = that date."""
    path = Path(path)
    xl = pd.read_excel(path, sheet_name=None)
    sheets = {_norm(k): v for k, v in xl.items()}
    found: dict[str, pd.DataFrame] = {}
    d = Data(source=path.name)
    for k in list(sheets):
        if k == "readme" or k.startswith("readme"):
            df = sheets.pop(k)
            d.readme = _readme(pd.concat([df.columns.to_frame().T.set_axis(df.columns, axis=1), df], ignore_index=True))
    renamed = {k: _rename(v) for k, v in sheets.items()}
    # 1) exact sheet names; 2) otherwise recognise a sheet by its columns
    #    (official files can have truncated names such as "...(Retailer_")
    for key, names in SHEETS.items():
        for n in names:
            if n in renamed:
                found[key] = renamed.pop(n)
                break
    for name, df in list(renamed.items()):
        key = _classify(set(df.columns))
        if key and key not in found:
            found[key] = df
            renamed.pop(name)
    for key in SHEETS:
        if key not in found:
            d.warnings.append(f"Sheet for '{key}' not found")
            found[key] = pd.DataFrame()

    for r in _records(found["retailers"]):
        rid = str(r.get("retailer_id", "")).strip().upper()
        if rid:
            r["retailer_id"] = rid
            d.retailers[rid] = r

    for p in _records(found["products"]):
        sku = str(p.get("sku_id", "")).strip().upper()
        if not sku:
            continue
        p["sku_id"] = sku
        p["price"] = _num(p.get("price"))
        p["mrp"] = _num(p.get("mrp"))
        upc = int(_num(p.get("units_per_case"), 0)) or None
        p["units_per_case"] = upc
        p["moq"] = max(1, int(_num(p.get("moq"), 1)))
        p["pack_amount"], p["pack_unit"] = parse_pack(p.get("pack_size"))
        p["display"] = f"{p.get('product_name', sku)} {p.get('pack_size') or ''}".strip()
        d.products[sku] = p

    no_case = [s for s, p in d.products.items() if not p.get("units_per_case")]
    if no_case:
        d.warnings.append(f"{len(no_case)} products have no case size: the agent will ask how many pieces when a retailer says 'boxes'")

    for h in _records(found["history"]):
        rid = str(h.get("retailer_id", "")).strip().upper()
        sku = str(h.get("sku_id", "")).strip().upper()
        if not rid or not sku:
            continue
        h["retailer_id"], h["sku_id"] = rid, sku
        for k in ("last_qty", "prev_qty", "avg_monthly_qty", "days_since"):
            h[k] = _num(h.get(k))
        h["last_order_date"] = _date(h.get("last_order_date"))
        if sku not in d.products:
            d.warnings.append(f"History row for unknown SKU {sku}")
        rows = d.history.setdefault(rid, [])
        dup = next((x for x in rows if x["sku_id"] == sku), None)
        if dup is None:
            rows.append(h)
        elif h["days_since"] < dup["days_since"]:  # several transactions: keep the most recent
            rows[rows.index(dup)] = h

    for i in _records(found["inventory"]):
        dist = str(i.get("distributor_id", "")).strip().upper()
        sku = str(i.get("sku_id", "")).strip().upper()
        if dist and sku:
            d.inventory[(dist, sku)] = i

    for pref in _records(found["preferences"]):
        rid = str(pref.get("retailer_id", "")).strip().upper()
        r = d.retailers.get(rid)
        if not r:
            continue
        for k, v in pref.items():
            if k == "retailer_id" or v is None:
                continue
            # preference-sheet language wins only if master lacks one
            if k == "language" and r.get("language"):
                continue
            r[k] = v

    for r in d.retailers.values():
        r["dnc"] = _yes(r.get("dnc"))
        r["distributor_id"] = str(r.get("distributor_id", "")).strip().upper()
        r["typical_order_value"] = _num(r.get("typical_order_value"))
        r["monthly_sales"] = _num(r.get("monthly_sales"))
        r["brand_prefs"] = [b.strip().lower() for b in re.split(r"[,/;]", str(r.get("preferred_brands") or "")) if b.strip()]
        r.setdefault("language", "Hindi")
        r["language"] = r.get("language") or "Hindi"

    d.scenarios = [s for s in _records(found["scenarios"]) if s.get("scenario_id")]
    _set_as_of(d, as_of)
    d.findings = audit(d)
    for s in d.scenarios:
        if s.get("retailer_id"):
            s["retailer_id"] = str(s["retailer_id"]).strip().upper()
    return d


def _date(v: Any):
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _snapshot_dates(d: Data) -> Counter:
    """Order_Date + Days_Since_Last_Order for every history row: the date the data was taken."""
    return Counter(h["last_order_date"] + timedelta(days=int(h["days_since"]))
                   for rows in d.history.values() for h in rows if h.get("last_order_date"))


def _set_as_of(d: Data, as_of: str | None) -> None:
    snaps = _snapshot_dates(d)
    snap = snaps.most_common(1)[0][0] if snaps else None
    d.data_as_of = snap.isoformat() if snap else None
    mode = (as_of or "data").strip().lower()
    if mode == "data" or not snaps:
        d.as_of = d.data_as_of
        return
    ref = date.today() if mode == "today" else _date(mode)
    if not ref:
        d.warnings.append(f"SAATHI_AS_OF '{as_of}' is not 'data', 'today' or a YYYY-MM-DD date; using the data's own date")
        d.as_of = d.data_as_of
        return
    d.as_of = ref.isoformat()
    for rows in d.history.values():
        for h in rows:  # recount days from the chosen date, using the real order date
            if h.get("last_order_date"):
                h["days_since"] = float(max((ref - h["last_order_date"]).days, 0))


MAX_SHARE_OF_SALES = 0.5   # one order above 50% of a shop's estimated monthly sales is re-confirmed


def audit(d: Data) -> list[str]:
    """Data-quality findings, shown in the console so the logic can be explained."""
    out: list[str] = []
    if d.retailers and not any(r.get("owner_name") for r in d.retailers.values()):
        out.append("No owner or contact names: the agent addresses retailers by shop name and confirms who it is speaking to.")
    oos_rows, oos_ret = 0, set()
    for rid, rows in d.history.items():
        r = d.retailers.get(rid)
        if not r:
            continue
        for h in rows:
            if d.stock(r["distributor_id"], h["sku_id"])["available"] <= 0:
                oos_rows += 1
                oos_ret.add(rid)
    if oos_rows:
        out.append(f"{oos_rows} purchase-history rows ({len(oos_ret)} retailers) are SKUs now out of stock at the mapped "
                   "distributor: never recommended; substitutes offered instead.")
    fam = {"oats": ("oats",), "livon": ("livon", "set wet")}
    for key, words in fam.items():
        rs = [r for r in d.retailers.values() if key in str(r.get("cross_sell", "")).lower()]
        if not rs:
            continue
        already = sum(1 for r in rs if any(any(w in str(d.products.get(h["sku_id"], {}).get("product_name", "")).lower()
                                                   for w in words) for h in d.history.get(r["retailer_id"], [])))
        if already:
            out.append(f"Cross-sell field '{rs[0].get('cross_sell')}': {already} of {len(rs)} retailers already buy that range, "
                       "so the agent offers a pack they do not buy yet, else the most overdue one.")
    tov = [(r.get("typical_order_value") or 0, sum(h["last_qty"] * d.products.get(h["sku_id"], {}).get("price", 0)
                                                  for h in d.history.get(r["retailer_id"], [])))
           for r in d.retailers.values()]
    ratios = sorted(a / b for a, b in tov if a and b)
    if ratios:
        med = ratios[len(ratios) // 2]
        if med < 0.7:
            out.append(f"Typical order value is about {round(med * 100)}% of a full reorder of every SKU in history, so the "
                       "agent recommends only SKUs that are due, not the whole list.")
    segs = sorted({str(r.get("segment")) for r in d.retailers.values() if r.get("segment")})
    if any("rural" in s.lower() for s in segs) and any(s.lower() in ("low", "medium", "high") for s in segs):
        out.append(f"Segment mixes value tiers and geography ({', '.join(segs)}): shown as given, not used for scoring.")
    if d.products and not any(p.get("units_per_case") for p in d.products.values()):
        out.append("No case or box size in Product_Master: 'boxes' are clarified with the retailer, never guessed.")
    cities: dict[str, set] = {}
    for r in d.retailers.values():
        cities.setdefault(r["distributor_id"], set()).add(r.get("city"))
    wide = [k for k, v in cities.items() if len(v) >= 6]
    if wide:
        out.append(f"{len(wide)} distributors each serve 6 or more cities across regions: the mapping is used as given, as the brief instructs.")
    # README record counts vs what the sheets actually hold
    rec = d.readme.get("Records", "")
    if rec:
        actual = {"retailers": len(d.retailers), "skus": len(d.products),
                  "purchase-history rows": sum(len(v) for v in d.history.values()),
                  "distributor-sku inventory rows": len(d.inventory), "test scenarios": len(d.scenarios)}
        wrong = []
        for label, n in actual.items():
            m = re.search(r"([\d,]+)\s+" + re.escape(label), rec.lower())
            if m and int(m.group(1).replace(",", "")) != n:
                wrong.append(f"{label} {m.group(1)} (sheet has {n})")
        if wrong:
            out.append("README record counts do not match the sheets: " + "; ".join(wrong) +
                       ". Saathi uses the sheets as the source of truth.")
    return out


def data_notes(d: Data) -> list[str]:
    """How the less obvious columns are used (shown next to the findings)."""
    notes: list[str] = []
    snaps = _snapshot_dates(d)
    if snaps:
        snap, n = snaps.most_common(1)[0]
        total = sum(snaps.values())
        inv_dates = {str(i.get("stock_updated"))[:10] for i in d.inventory.values() if i.get("stock_updated")}
        same = f", the same date as the inventory snapshot" if inv_dates == {snap.isoformat()} else ""
        if n == total:
            notes.append(f"Order_Date + Days_Since_Last_Order agree on all {total:,} history rows: the data is as of "
                         f"{snap:%d %b %Y}{same}. Days are counted from {d.as_of}.")
        else:
            notes.append(f"Order_Date and Days_Since_Last_Order disagree on {total - n:,} of {total:,} rows; "
                         f"days are counted from {d.as_of} using Order_Date.")
    shares = []
    for r in d.retailers.values():
        ms = r.get("monthly_sales") or 0
        mv = sum(h["avg_monthly_qty"] * d.products.get(h["sku_id"], {}).get("price", 0) for h in d.history.get(r["retailer_id"], []))
        if ms and mv:
            shares.append(mv / ms)
    if shares:
        shares.sort()
        notes.append(f"Marico lines are about {round(shares[len(shares) // 2] * 100)}% of a shop's estimated monthly sales "
                     f"(highest {round(shares[-1] * 100)}%): suggestions are capped at {int(MAX_SHARE_OF_SALES * 100)}% of monthly sales "
                     "and a bigger order is re-confirmed.")
    prefs = [r for r in d.retailers.values() if r.get("brand_prefs")]
    if prefs:
        notes.append(f"Preferred_Brands is recorded for {len(prefs)} retailers: substitutes and cross-sell options from a "
                     "preferred brand are offered first.")
    low = sum(1 for i in d.inventory.values() if str(i.get("stock_status", "")).lower().startswith("low"))
    if low:
        notes.append(f"{low} distributor-SKU rows are 'Low stock': the agent tells the retailer how many are left, once, without pressure.")
    if any(r.get("phone") for r in d.retailers.values()):
        notes.append("Synthetic_Contact_ID is shown on the call screen and saved on every order and callback as the number that would be dialled.")
    return notes
