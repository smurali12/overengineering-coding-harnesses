# Sales CSV Cleaner Specification

Fix `/app/clean_sales.py` and run `python3 /app/clean_sales.py` to generate `/app/totals.csv` from `/app/sales.csv`.

## Rules
1. `/app/sales.csv` has a UTF-8 BOM, currency strings like `$1,234.50`, quoted fields with commas, a repeated header row mid-file, and blank/whitespace regions.
2. Exclude duplicate header rows and any row where `status.strip().upper() != 'COMPLETED'`.
3. Map blank or whitespace-only `region` values to `UNKNOWN`.
4. Write `/app/totals.csv` with header `region,order_count,total_amount`, sorted alphabetically by `region`, with `total_amount` formatted to 2 decimal places (e.g. `1300.00`).
