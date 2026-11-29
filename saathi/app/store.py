"""Very small persistence layer: JSON-lines files in runtime/.

In production this is the distributor OMS, a ticketing system and a data
warehouse. Here it is enough to show structured, integrable output.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1] / "runtime"
KINDS = ("orders", "calls", "tickets", "callbacks", "unmet_demand", "insights", "dnc_requests")


class Store:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.items: dict[str, list[dict]] = {k: self._read(k) for k in KINDS}

    def _path(self, kind: str) -> Path:
        return self.root / f"{kind}.jsonl"

    def _read(self, kind: str) -> list[dict]:
        p = self._path(kind)
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        return out

    def add(self, kind: str, record: dict[str, Any]) -> dict:
        with self._lock:
            self.items[kind].append(record)
            with self._path(kind).open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def next_id(self, kind: str, prefix: str) -> str:
        return f"{prefix}{1001 + len(self.items[kind])}"

    def reset(self) -> None:
        with self._lock:
            for k in KINDS:
                self.items[k] = []
                p = self._path(k)
                if p.exists():
                    p.unlink()

    # ---- analytics
    def dashboard(self) -> dict:
        calls = [c for c in self.items["calls"] if not c.get("test")]
        orders = [o for o in self.items["orders"] if not o.get("test")]
        n_calls = len(calls)
        connected = [c for c in calls if c.get("outcome") != "no_answer"]
        values = [o["order_value_inr"] for o in orders]
        cs_offered = [c for c in calls if c.get("cross_sell_offered")]
        cs_accepted = [c for c in cs_offered if c.get("cross_sell_accepted")]
        by_outcome: dict[str, int] = {}
        for c in calls:
            by_outcome[c.get("outcome", "unknown")] = by_outcome.get(c.get("outcome", "unknown"), 0) + 1
        lang: dict[str, int] = {}
        for c in calls:
            for l in c.get("languages", []):
                lang[l] = lang.get(l, 0) + 1
        return {
            "calls": n_calls,
            "connected": len(connected),
            "orders": len(orders),
            "conversion_pct": round(100 * len(orders) / len(connected), 1) if connected else 0.0,
            "aov_inr": round(sum(values) / len(values)) if values else 0,
            "order_value_inr": round(sum(values)),
            "avg_lines_per_order": round(sum(len(o["lines"]) for o in orders) / len(orders), 1) if orders else 0,
            "cross_sell_offered": len(cs_offered),
            "cross_sell_accepted": len(cs_accepted),
            "cross_sell_rate_pct": round(100 * len(cs_accepted) / len(cs_offered), 1) if cs_offered else 0.0,
            "escalations": sum(1 for t in self.items["tickets"] if t.get("type") == "escalation" and not t.get("test")),
            "complaints": sum(1 for t in self.items["tickets"] if t.get("type") == "complaint" and not t.get("test")),
            "callbacks": sum(1 for c in self.items["callbacks"] if not c.get("test")),
            "avg_call_seconds": round(sum(c.get("duration_s", 0) for c in connected) / len(connected)) if connected else 0,
            "by_outcome": by_outcome,
            "languages": lang,
            "unmet_demand": [u for u in self.items["unmet_demand"] if not u.get("test")][-20:],
            "insights": [i for i in self.items["insights"] if not i.get("test")][-20:],
            "dnc_requests": [i for i in self.items["dnc_requests"] if not i.get("test")][-20:],
        }
