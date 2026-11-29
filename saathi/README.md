# Saathi: an AI sales agent for General Trade

Prototype for the **Marico x IIT Madras "AI-Powered General Trade Telecalling" challenge**.

Saathi decides which kirana stores to call today, calls them in their own language, builds a
personalised order from their purchase history and live distributor stock, reads it back, and
writes a structured order for the distributor's order management system.

> **The AI talks, the code decides.** The language model handles conversation and intent. Prices,
> stock caps, unit conversion, totals and the confirmation rule are enforced by deterministic code,
> so the agent cannot invent a price or sell stock that does not exist.

All data is synthetic. No real calls are placed: the "call" runs in your browser, with you
playing the shopkeeper.

---

## What it does

| Module | What you see | Brief requirements covered |
| --- | --- | --- |
| **Call Planner** | Every outlet scored on reorder due-ness × typical order value × reachability, filtered by calling window and do-not-call flag | When to call, personalisation |
| **Live Call** | Two-way voice call in Hindi, English or another Indian language; live transcript, order cart and the agent's reasoning | Voice, identification, language, recommendations, inventory, units, cross-sell, read-back, confirmation, escalation |
| **Orders** | The OMS-ready JSON record for each confirmed order | Structured output, integration |
| **Command Centre** | Conversion, average order value, cross-sell success, escalations, callbacks, unmet demand | Business impact |
| **Test Bench** | A second AI plays the retailer for the 19 official scenarios + the 6 surprise scenarios; rule checks + AI reviewer give pass or fail | Reliability, exception handling |

---

## Run it (about 5 minutes)

**You need:** Python 3.10 or newer, Google Chrome, and a free Gemini API key.

1. **Get a key:** go to <https://aistudio.google.com/apikey>, sign in, click *Create API key*, copy it.
2. **Download** this repository and open a terminal in its folder.
3. **Start it:**
   - Mac / Linux: `./run.sh`
   - Windows: double-click `run.bat`

   The first run creates a `.env` file and stops. Open `.env`, paste your key after
   `GEMINI_API_KEY=`, save, and run the same command again.
4. Open **<http://127.0.0.1:8000>** in **Chrome** and allow the microphone when asked.

Manual alternative:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then paste your key into .env
python -m app.main
```

If Google renames its models and you see "model not found", change `LLM_MODEL` in `.env`
to a current Gemini Flash model name (default is the stable gemini-3.6-flash; busy models fall back automatically via LLM_FALLBACK_MODELS) from <https://ai.google.dev/gemini-api/docs/models>.

---

## Demo script (5 minutes)

1. **Call Planner:** set the time to 10:30 and pick **Mahalaxmi Agency (R064)**, or use 17:30, the busiest calling window. Show "Call now" vs "Scheduled" vs "Do not call".
   Click an outlet to show *why* it is in the queue and what Saathi will suggest.
2. **Call:** click *Call*. Saathi greets the owner by name in Hindi and recalls the last order.
   Speak (or type) as the shopkeeper. Watch the order cart and the reasoning panel.
3. **Surprise scenarios** (use the quick-reply chips or say them):
   - *"Can we talk in English?"* : Saathi switches language in the same turn.
   - With R064, ask for Parachute 200 ml: it is out of stock at distributor D007, so Saathi refuses it and offers an in-stock alternative.
   - *"Pichhli baar galat maal aaya tha"* : complaint ticket, then the order continues, with no cross-sell.
   - Change a quantity after the read-back: Saathi reads the order back again before confirming.
   - *"2 box bhej do"* : the official data has no case size, so Saathi asks how many pieces instead of guessing.
   - *"Abhi busy hoon, shaam ko call karo"* : callback booked, no pressure.
4. **Orders:** open the JSON record the distributor would receive.
5. **Command Centre:** KPIs, the escalation queue, and unmet demand as a signal for supply.
6. **Test Bench:** click *Run all*, or run one surprise scenario live.

---

## How it works

```
Browser (mic + speaker, Web Speech API)
   │  retailer words ▲ agent reply
   ▼                 │
FastAPI server ── Agent loop (LLM with tool calling, Gemini by default)
                     │  tool calls
                     ▼
        Business logic (app/logic.py, deterministic)
        planner · recommender · stock check · unit parser · order state
                     │
        Workbook data · Orders · Tickets · Callbacks · Unmet demand (runtime/*.jsonl)
```

### Business rules (all in `app/logic.py`)

- **When to call:** an outlet is due when its value-weighted DueRatio (days since last order ÷ usual
  cycle) is at least 0.8. Priority = min(DueRatio, 2) × typical order value × reachability.
  Calls happen inside the outlet's preferred window. Do-not-call is never dialled.
- **What to recommend:** SKUs from purchase history, most overdue first, only if in stock at the
  *mapped* distributor; out-of-stock SKUs get the nearest in-stock substitute.
- **How much:** max(last qty, avg monthly qty × days since / 30), capped at 1.5 × monthly average,
  rounded to whole cases when close, capped by available stock. The due suggestions together stay
  within 50% of the shop's `Estimated_Monthly_Sales_INR` (Marico lines are about 15% of it in the data).
- **Cross-sell:** once per call, after the core order, never after a complaint. Candidate =
  Cross_Sell_Opportunity field, else the SKU most stocked by similar outlets nearby, else a pack upsell.
- **Escalate:** credit, scheme or billing requests; asks for a person; still upset after a complaint;
  not understood twice. Quantities above 2× the monthly average, or an order above half of the shop's
  estimated monthly sales, need a re-confirm and are flagged for review.
- **Alternatives:** substitutes and cross-sell options from the retailer's `Preferred_Brands` come first.
- **Low stock:** when `Stock_Status` is "Low stock", the agent may say once how many are left, as a fact.

### Guardrails enforced in code

- `add_or_update_item` refuses quantities above `Available_Stock_Units` and returns what is available.
- Units (piece, dozen, litre, kg) convert using pack size. Boxes convert only if Product_Master has a case size; otherwise the agent asks.
- The agent confirms it is speaking to the right person before mentioning any purchase history.
- `confirm_order` fails unless the order was read back **after its last change**.
- Order values use `Distributor_Billing_Price_INR`; MRP is reference only.
- Every tool call is logged per call and shown live in the reasoning panel.

---

## Data: the official data pack

Saathi reads `data/Marico_Synthetic_Data_Final.xlsx`, the synthetic data pack supplied with the challenge:
README, Retailer_Master (100 retailers), Product_Master (20 SKUs), Purchase_History (1,000 rows),
Distributor_Inventory (10 distributors x 20 SKUs), Retailer_Preferences and Call_Scenarios (19).

The loader (`app/data.py`) recognises sheets by their columns, so renamed or truncated sheet names still
load. It also audits the data on start-up; the findings appear in **Command Centre > Data checks** and at
<http://127.0.0.1:8000/api/health>. The current pack has these issues, each handled in the logic:

| Finding | How Saathi handles it |
| --- | --- |
| README says 20 scenarios and 100 inventory rows; the file has 19 and 200 | Uses what is in the file |
| No owner or contact names, only shop names | Addresses the retailer by shop name and confirms identity first |
| 80 purchase-history rows (50 retailers) are SKUs now out of stock at the mapped distributor | Never recommended; in-stock substitutes offered |
| The cross-sell field names ranges many retailers already buy (13 of 13 Oats, 17 of 19 Livon/Set Wet) | Offers a pack they do not buy yet, else the most overdue pack in that range |
| Typical order value is about 39% of a full reorder of every SKU in history | Recommends only SKUs that are due |
| Segment mixes value tiers with "Rural / Semi-urban" | Shown as given, not used in scoring |
| No case or box size | "Boxes" are clarified, never guessed (scenario CS07) |
| Each distributor serves 10 cities across regions | Mapping used as given, as the brief instructs |

### Every column is used

| Sheet | Column | Used for |
| --- | --- | --- |
| README | Order, Unit, Inventory, Pricing, Contact rules; Records | Rules enforced in code; record counts checked against the sheets |
| Retailer_Master | Retailer_ID, Retailer_Name, City, State | Identity check, addressing the shop, call context |
| | Preferred_Language | Opening language of the call |
| | Outlet_Type, Retailer_Segment | Call context; similar-outlet matching (segment is not used in scoring) |
| | Distributor_ID | Which distributor's stock every check uses |
| | Synthetic_Contact_ID | Shown on the call screen; saved on orders and callbacks |
| | Estimated_Monthly_Sales_INR | Cap on suggestions and re-confirm of very large orders |
| Product_Master | SKU_ID, Brand, Product_Name, Pack_Size, Category | Search, unit conversion, substitutes |
| | Distributor_Billing_Price_INR, MRP_INR | Order value (billing price); MRP for reference only |
| | Selling_Unit, MOQ_Units | Units said back to the retailer; minimum order enforced |
| Purchase_History | Last / Previous / Average monthly quantity, Days_Since_Last_Order | Due-ness, suggested quantity, unusual-order check |
| | Order_Date | Fixes the data date (all rows agree: 20 Nov 2026); lets days be recounted from any date |
| | Transaction_ID | Row identifier only |
| Distributor_Inventory | Available_Stock_Units, Stock_Status, Last_Updated | Stock caps, out-of-stock blocks, low-stock mention, "stock as of" |
| Retailer_Preferences | Preferred_Calling_Window, Purchase_Frequency_Days, Typical_Order_Value_INR | When to call, cycle, priority |
| | Preferred_Brands | Ranking of substitutes and cross-sell options |
| | Cross_Sell_Opportunity, Do_Not_Call_Flag | The one cross-sell offer; never dialling DNC outlets |
| Call_Scenarios | All 5 columns | Replayed and graded in the Test Bench |

Days since last order are counted from the data's own date by default, so the demo matches the
inventory snapshot. Set `SAATHI_AS_OF=today` (or a date such as `2026-12-02`) in `.env` to count
from another day using `Order_Date`.

To use another workbook, set `SAATHI_DATA_FILE=data/<file>.xlsx` in `.env`.
`data/marico_synthetic_workbook.xlsx` is an earlier self-made dataset kept as a test fixture.

## Project layout

```
app/
  main.py        API + serves the console
  agent.py       system prompt and the tool-calling loop
  session.py     one live call: tools, order state, transcript, records
  logic.py       planner, recommender, cross-sell, units, order state (no AI here)
  data.py        tolerant workbook loader
  llm.py         OpenAI-compatible client (Gemini by default) + scripted fake for tests
  testbench.py   simulated retailer, rule checks, AI reviewer
  store.py       orders, calls, tickets, callbacks, unmet demand (JSON lines)
static/          one-page console (HTML, CSS, JS; no build step)
data/            synthetic workbook
scripts/         synthetic data generator
tests/           offline tests (no API key needed)
```

## Tests

```bash
python -m pytest -q
```

These cover unit conversion, product search, planner rules, stock caps, the read-back rule,
one cross-sell per call, unusual-quantity re-confirmation, a full scripted call, and how each
less obvious column is used (`tests/test_columns.py`). They run without an API key.

## Known limits of the prototype

- Browser speech is good for a demo, not production: real calls need telephony, streaming Indic
  speech-to-text and a natural text-to-speech voice.
- Hindi and English are the best supported. Other languages depend on the voices Chrome has on
  your machine.
- Data lives in an Excel file and JSON-lines files; production would use the distributor
  DMS and OMS APIs.
