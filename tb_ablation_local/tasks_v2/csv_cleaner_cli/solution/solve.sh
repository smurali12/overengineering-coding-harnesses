#!/usr/bin/env bash
set -euo pipefail
cat > /app/clean_sales.py <<'PY'
import csv
from collections import defaultdict
from decimal import Decimal

SRC = "/app/sales.csv"
DST = "/app/totals.csv"


def main():
    totals = defaultdict(Decimal)
    counts = defaultdict(int)
    with open(SRC, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("region") or "").strip() == "region" and (row.get("status") or "").strip() == "status":
                continue
            if (row.get("status") or "").strip().upper() != "COMPLETED":
                continue
            r = (row.get("region") or "").strip() or "UNKNOWN"
            amt = Decimal((row.get("amount") or "").strip().replace("$", "").replace(",", ""))
            totals[r] += amt
            counts[r] += 1
    with open(DST, "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(["region", "order_count", "total_amount"])
        for r in sorted(totals.keys()):
            w.writerow([r, counts[r], f"{totals[r]:.2f}"])


if __name__ == "__main__":
    main()
PY
python3 /app/clean_sales.py
