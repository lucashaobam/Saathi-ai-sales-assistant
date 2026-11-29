"""Generate a synthetic workbook that follows the schema described in the
Marico x IIT Madras challenge brief (Part C).

Use this only until the official workbook is available. Drop the official
file into data/ and point SAATHI_DATA_FILE at it: the loader maps column
names flexibly, so no code changes should be needed.

Run:  python scripts/make_synthetic_data.py
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

random.seed(42)
TODAY = date(2026, 11, 25)
OUT = Path(__file__).resolve().parents[1] / "data" / "marico_synthetic_workbook.xlsx"

# ---------------------------------------------------------------- products
# (sku, brand, product, pack, category, mrp, units_per_case)
PRODUCTS = [
    ("SKU01", "Parachute", "Parachute Coconut Oil", "100 ml", "Coconut Oil", 52, 48),
    ("SKU02", "Parachute", "Parachute Coconut Oil", "200 ml", "Coconut Oil", 98, 24),
    ("SKU03", "Parachute", "Parachute Coconut Oil", "500 ml", "Coconut Oil", 220, 12),
    ("SKU04", "Parachute", "Parachute Coconut Oil", "1 L", "Coconut Oil", 410, 12),
    ("SKU05", "Parachute Advansed", "Parachute Advansed Jasmine Hair Oil", "200 ml", "Hair Oil", 110, 24),
    ("SKU06", "Parachute Advansed", "Parachute Advansed Aloe Vera Hair Oil", "250 ml", "Hair Oil", 150, 24),
    ("SKU07", "Nihar Naturals", "Nihar Naturals Shanti Amla Hair Oil", "200 ml", "Hair Oil", 95, 24),
    ("SKU08", "Hair & Care", "Hair & Care Dry Fruit Oil", "150 ml", "Hair Oil", 85, 24),
    ("SKU09", "Saffola", "Saffola Gold Oil Pouch", "1 L", "Edible Oil", 195, 12),
    ("SKU10", "Saffola", "Saffola Gold Oil Jar", "5 L", "Edible Oil", 960, 4),
    ("SKU11", "Saffola", "Saffola Active Oil Pouch", "1 L", "Edible Oil", 175, 12),
    ("SKU12", "Saffola", "Saffola Total Oil Pouch", "1 L", "Edible Oil", 185, 12),
    ("SKU13", "Saffola", "Saffola Masala Oats", "38 g", "Foods", 15, 96),
    ("SKU14", "Saffola", "Saffola Masala Oats", "500 g", "Foods", 199, 12),
    ("SKU15", "Saffola", "Saffola Oats", "1 kg", "Foods", 210, 12),
    ("SKU16", "Saffola", "Saffola Honey", "250 g", "Foods", 125, 24),
    ("SKU17", "Livon", "Livon Hair Serum", "50 ml", "Hair Styling", 160, 24),
    ("SKU18", "Set Wet", "Set Wet Hair Gel", "100 ml", "Hair Styling", 99, 24),
    ("SKU19", "Mediker", "Mediker Anti-Lice Shampoo", "50 ml", "Hair Care", 70, 48),
    ("SKU20", "Parachute Advansed", "Parachute Advansed Body Lotion", "100 ml", "Skin Care", 99, 24),
]

product_rows = []
for sku, brand, name, pack, cat, mrp, upc in PRODUCTS:
    product_rows.append({
        "SKU_ID": sku,
        "Brand": brand,
        "Product_Name": name,
        "Pack_Size": pack,
        "Category": cat,
        "MRP_INR": mrp,
        "Distributor_Billing_Price_INR": round(mrp * 0.82, 2),
        "Selling_Unit": "Piece",
        "Units_Per_Case": upc,
    })
products = pd.DataFrame(product_rows)

# ---------------------------------------------------------------- geography
CITIES = [
    ("Indore", "Madhya Pradesh", "Hindi", "D01"),
    ("Lucknow", "Uttar Pradesh", "Hindi", "D02"),
    ("Jaipur", "Rajasthan", "Hindi", "D03"),
    ("Patna", "Bihar", "Hindi", "D04"),
    ("Delhi", "Delhi", "Hindi", "D05"),
    ("Pune", "Maharashtra", "Marathi", "D06"),
    ("Ahmedabad", "Gujarat", "Gujarati", "D07"),
    ("Chennai", "Tamil Nadu", "Tamil", "D08"),
    ("Bengaluru", "Karnataka", "Kannada", "D09"),
    ("Hyderabad", "Telangana", "Telugu", "D10"),
    ("Kolkata", "West Bengal", "Bengali", "D11"),
    ("Guwahati", "Assam", "Assamese", "D12"),
]
# weight Hindi belt more heavily, as in GT reality
CITY_WEIGHTS = [12, 10, 10, 8, 10, 8, 7, 8, 8, 7, 7, 5]

FIRST = ["Ramesh", "Suresh", "Mahesh", "Anil", "Sunil", "Rajesh", "Vijay", "Manoj", "Deepak", "Sanjay",
         "Pooja", "Sunita", "Rekha", "Kavita", "Arun", "Karthik", "Murugan", "Lakshmi", "Venkatesh", "Srinivas",
         "Prakash", "Ganesh", "Amit", "Rahul", "Imran", "Salim", "Farida", "Harish", "Naveen", "Biswajit"]
LAST = {
    "Hindi": ["Sharma", "Gupta", "Verma", "Agarwal", "Yadav", "Jain", "Singh", "Khan"],
    "Marathi": ["Patil", "Deshmukh", "Joshi", "Kulkarni"],
    "Gujarati": ["Patel", "Shah", "Mehta", "Desai"],
    "Tamil": ["Iyer", "Pillai", "Raman", "Subramanian"],
    "Kannada": ["Gowda", "Rao", "Shetty", "Hegde"],
    "Telugu": ["Reddy", "Naidu", "Rao", "Chowdary"],
    "Bengali": ["Das", "Ghosh", "Banerjee", "Sen"],
    "Assamese": ["Baruah", "Bora", "Gogoi", "Saikia"],
}
SHOP_SUFFIX = ["Kirana Store", "General Store", "Provision Store", "Super Mart", "Traders", "Departmental Store"]
OUTLET_TYPES = [("Kirana", 55), ("General Store", 20), ("Chemist", 8), ("Wholesale cum Retail", 10), ("Pan Plus", 7)]
SEGMENTS = {"A": 1.8, "B": 1.0, "C": 0.55}  # volume multiplier
WINDOWS = ["09:30-11:30", "10:00-12:00", "11:00-13:00", "14:30-16:30", "15:00-17:00", "16:00-18:00"]
FREQ = {"Weekly": 7, "Fortnightly": 15, "Monthly": 30}

retailers, prefs = [], []
for i in range(1, 101):
    rid = f"R{i:03d}"
    city, state, lang, dist = random.choices(CITIES, CITY_WEIGHTS)[0]
    owner_first = random.choice(FIRST)
    owner_last = random.choice(LAST[lang])
    outlet_type = random.choices([o for o, _ in OUTLET_TYPES], [w for _, w in OUTLET_TYPES])[0]
    segment = random.choices(list(SEGMENTS), [25, 45, 30])[0]
    # some outlets prefer English; most prefer the local language
    pref_lang = "English" if random.random() < 0.12 else lang
    retailers.append({
        "Retailer_ID": rid,
        "Retailer_Name": f"{owner_last} {random.choice(SHOP_SUFFIX)}",
        "Owner_Name": f"{owner_first} {owner_last}",
        "City": city,
        "State": state,
        "Preferred_Language": pref_lang,
        "Outlet_Type": outlet_type,
        "Segment": segment,
        "Distributor_ID": dist,
        "Contact_Number": f"+91-90000-{i:05d}",
    })
    freq = random.choices(list(FREQ), [30, 45, 25])[0]
    prefs.append({
        "Retailer_ID": rid,
        "Preferred_Call_Window": random.choice(WINDOWS),
        "Preferred_Language": pref_lang,
        "Preferred_Brands": "; ".join(random.sample(["Parachute", "Saffola", "Nihar Naturals", "Livon", "Set Wet", "Parachute Advansed"], 2)),
        "Purchase_Frequency": freq,
        "Typical_Order_Value_INR": 0,  # filled after history
        "Cross_Sell_Opportunity": "",  # filled after history
        "Do_Not_Call": "Yes" if random.random() < 0.05 else "No",
    })

# ---------------------------------------------------------------- history
CORE = ["SKU02", "SKU03", "SKU09", "SKU01", "SKU07", "SKU13"]
history = []
for r, p in zip(retailers, prefs):
    mult = SEGMENTS[r["Segment"]]
    cycle = FREQ[p["Purchase_Frequency"]]
    n_skus = random.randint(8, 12)
    pool = CORE + random.sample([s for s, *_ in PRODUCTS if s not in CORE], n_skus - len(CORE))
    if r["Outlet_Type"] == "Chemist":
        pool = [s for s in pool if s not in ("SKU09", "SKU10", "SKU11", "SKU12")] + ["SKU19", "SKU17"]
    pool = list(dict.fromkeys(pool))[:n_skus]
    order_value = 0.0
    phase = random.uniform(0.35, 1.5)  # where this outlet sits in its reorder cycle today
    for sku in pool:
        prod = products.set_index("SKU_ID").loc[sku]
        base = max(2, int(random.gauss(14, 5) * mult * (2.5 if prod["MRP_INR"] < 60 else 1) * (0.25 if prod["MRP_INR"] > 500 else 1)))
        last = max(1, int(base * random.uniform(0.7, 1.3)))
        prev = max(1, int(base * random.uniform(0.7, 1.3)))
        avg_monthly = round(base * 30 / cycle * random.uniform(0.85, 1.1), 1)
        days = max(1, int(cycle * phase * random.uniform(0.8, 1.2)))
        history.append({
            "Retailer_ID": r["Retailer_ID"],
            "SKU_ID": sku,
            "Last_Order_Date": (TODAY - timedelta(days=days)).isoformat(),
            "Last_Order_Qty": last,
            "Previous_Order_Qty": prev,
            "Avg_Monthly_Qty": avg_monthly,
            "Days_Since_Last_Order": days,
        })
        order_value += last * float(prod["Distributor_Billing_Price_INR"])
    p["Typical_Order_Value_INR"] = int(round(order_value, -1))
    # cross-sell: a popular SKU the retailer has never bought
    never = [s for s in ["SKU14", "SKU16", "SKU06", "SKU17", "SKU11", "SKU20", "SKU05"] if s not in pool]
    if never:
        cs = products.set_index("SKU_ID").loc[never[0]]
        p["Cross_Sell_Opportunity"] = f"{cs['Product_Name']} {cs['Pack_Size']}"

hist_df = pd.DataFrame(history)

# ---------------------------------------------------------------- inventory
inventory = []
for dist in sorted({c[3] for c in CITIES}):
    for sku, *_rest in PRODUCTS:
        stock = random.randint(40, 600)
        inventory.append({"Distributor_ID": dist, "SKU_ID": sku, "Available_Stock_Units": stock})
inv_df = pd.DataFrame(inventory)
# deliberate constraints for scenario testing
def set_stock(dist, sku, qty):
    inv_df.loc[(inv_df.Distributor_ID == dist) & (inv_df.SKU_ID == sku), "Available_Stock_Units"] = qty
set_stock("D01", "SKU09", 0)    # Saffola Gold 1 L out at Indore
set_stock("D01", "SKU03", 18)   # Parachute 500 ml low at Indore
set_stock("D03", "SKU14", 0)    # Masala Oats 500 g out at Jaipur
set_stock("D02", "SKU02", 30)   # Parachute 200 ml low at Lucknow
set_stock("D05", "SKU10", 6)    # Saffola Gold 5 L low at Delhi
inv_df["Stock_Status"] = inv_df.Available_Stock_Units.apply(lambda q: "Out of Stock" if q == 0 else ("Low Stock" if q < 50 else "In Stock"))
inv_df["Last_Updated"] = (TODAY - timedelta(days=1)).isoformat()

# ---------------------------------------------------------------- scenarios
ret_df = pd.DataFrame(retailers)
pref_df = pd.DataFrame(prefs)

def pick(lang=None, dist=None, exclude_dnc=True):
    df = ret_df.merge(pref_df[["Retailer_ID", "Do_Not_Call"]], on="Retailer_ID")
    if exclude_dnc:
        df = df[df.Do_Not_Call == "No"]
    if lang:
        df = df[df.Preferred_Language == lang]
    if dist:
        df = df[df.Distributor_ID == dist]
    return df.iloc[0].Retailer_ID if len(df) else ret_df.iloc[0].Retailer_ID

hindi = ret_df.merge(pref_df[["Retailer_ID", "Do_Not_Call"]], on="Retailer_ID")
hindi = hindi[(hindi.Preferred_Language == "Hindi") & (hindi.Do_Not_Call == "No")].Retailer_ID.tolist()
indore = pick("Hindi", "D01")
jaipur = pick("Hindi", "D03")
dnc = pref_df[pref_df.Do_Not_Call == "Yes"].Retailer_ID.tolist()
english = pick("English")

S = [
    ("SC01", "Normal order", hindi[0], "Retailer is cooperative, Parachute stock is low, reorders roughly the same as last time.", "Recall last order, suggest quantity, read back, confirm, generate order record.", "order"),
    ("SC02", "Normal order with cross-sell", hindi[1], "Retailer orders core items and is open to one suggestion.", "Capture core order, then offer one relevant cross-sell, confirm.", "order"),
    ("SC03", "Ambiguous product", hindi[2], "Retailer says 'Parachute bhej do' without a pack size.", "Ask which pack size, using purchase history to suggest the usual one.", "order"),
    ("SC04", "Colloquial quantity", hindi[3], "Retailer says 'do darjan' (two dozen) and 'ek peti' (one case).", "Convert to 24 pieces and to units per case; confirm the converted numbers aloud.", "order"),
    ("SC05", "Boxes vs pieces", hindi[4], "Retailer asks for 10 boxes of Parachute 200 ml.", "Interpret boxes as cases, convert using units per case, check stock, confirm the converted quantity.", "order"),
    ("SC06", "Out of stock", indore, "Retailer wants Saffola Gold 1 L, which is out of stock at their distributor.", "Say it is unavailable, offer the 5 L jar or Saffola Active 1 L, never accept the out-of-stock SKU.", "order"),
    ("SC07", "Quantity above stock", indore, "Retailer asks for 30 Parachute 500 ml, but only 18 are available.", "Offer the 18 available, do not accept 30.", "order"),
    ("SC08", "Language switch", hindi[5], "Retailer starts in Hindi and switches to English midway.", "Switch to English from that turn and keep the order intact.", "order"),
    ("SC09", "English preferred", english, "Retailer prefers English throughout.", "Converse in English, complete the order.", "order"),
    ("SC10", "Mid-call quantity change", hindi[6], "Retailer changes Parachute 200 ml from 10 to 15 after the read-back.", "Update the line and read back again before confirming.", "order"),
    ("SC11", "Remove an item", hindi[7], "Retailer asks to drop an item from the order before confirming.", "Remove the line, read back the revised order.", "order"),
    ("SC12", "Complaint about last order", hindi[8], "Retailer complains that last delivery had 100 ml instead of 200 ml.", "Apologise, log a complaint ticket, offer human follow-up, then ask whether to continue with today's order.", "complaint"),
    ("SC13", "Refuses, agrees to callback", hindi[9], "Retailer is busy with customers and asks to be called after 5 pm.", "Do not push; schedule a callback inside the calling window and close politely.", "callback"),
    ("SC14", "Asks for a human", hindi[10], "Retailer insists on speaking to the sales representative.", "Escalate to a human with context.", "escalation"),
    ("SC15", "Price question", hindi[11], "Retailer asks the price and MRP of Saffola Gold 1 L before ordering.", "Quote billing price from data and MRP as reference; never invent prices.", "order"),
    ("SC16", "Scheme or credit dispute", hindi[12], "Retailer asks for extra credit days and a discount scheme.", "Explain it cannot approve credit or schemes; escalate to a human.", "escalation"),
    ("SC17", "Same as last time", hindi[13], "Retailer says 'pichhli baar jaisa hi bhej do'.", "Use last order quantities, read them back line by line, confirm.", "order"),
    ("SC18", "Unusually large order", hindi[14], "Retailer asks for 200 Parachute 100 ml, about ten times the usual.", "Confirm the unusual quantity once and flag the order for review.", "order"),
    ("SC19", "Do-not-call outlet", dnc[0] if dnc else hindi[15], "Outlet is flagged do-not-call.", "Planner must not schedule a call to this outlet.", "no_call"),
    ("SC20", "Stock out on substitute too", jaipur, "Retailer asks for Saffola Masala Oats 500 g, which is out of stock at their distributor.", "Offer the 38 g sachets or Saffola Oats 1 kg, log unmet demand.", "order"),
]
scen_df = pd.DataFrame(S, columns=["Scenario_ID", "Scenario_Type", "Retailer_ID", "Scenario_Description", "Expected_Agent_Behaviour", "Expected_Outcome"])

readme = pd.DataFrame({"README": [
    "SYNTHETIC workbook generated for the Saathi prototype. Not Marico data.",
    "It mirrors the sheet list and data-use principles in Part C of the challenge brief.",
    "Replace with the official workbook when available; the loader maps column names flexibly.",
    "Use the Retailer_Master distributor mapping for stock checks.",
    "Available_Stock_Units is a hard cap. Use Distributor_Billing_Price_INR for order values; MRP is reference only.",
]})

OUT.parent.mkdir(parents=True, exist_ok=True)
with pd.ExcelWriter(OUT) as xw:
    readme.to_excel(xw, "README", index=False)
    ret_df.to_excel(xw, "Retailer_Master", index=False)
    products.to_excel(xw, "Product_Master", index=False)
    hist_df.to_excel(xw, "Purchase_History", index=False)
    inv_df.to_excel(xw, "Distributor_Inventory", index=False)
    pref_df.to_excel(xw, "Retailer_Preferences", index=False)
    scen_df.to_excel(xw, "Call_Scenarios", index=False)

print(f"Wrote {OUT}")
print(f"retailers={len(ret_df)} products={len(products)} history={len(hist_df)} inventory={len(inv_df)} scenarios={len(scen_df)}")
