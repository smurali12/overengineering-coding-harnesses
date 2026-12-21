import csv
from collections import defaultdict

SRC = '/app/sales.csv'
DST = '/app/totals.csv'


def main():
    totals = defaultdict(float)
    counts = defaultdict(int)
    # BUG: missing utf-8-sig, doesn't skip duplicate header/cancelled, fails on $, commas, unsorted
    with open(SRC, 'r', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            r = row['region']
            totals[r] += float(row['amount'])
            counts[r] += 1
    with open(DST, 'w', newline='', encoding='utf-8') as out:
        w = csv.writer(out)
        w.writerow(['region', 'order_count', 'total_amount'])
        for r in totals:
            w.writerow([r, counts[r], totals[r]])


if __name__ == '__main__':
    main()
