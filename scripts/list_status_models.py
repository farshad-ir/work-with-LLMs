import json
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = ROOT / "data" / "large_catalog.json"

with CATALOG_PATH.open(encoding="utf-8") as f:
    catalog = json.load(f)

statuses = ("untested", "confirmed", "failed")

counts = defaultdict(lambda: {
    status: 0 for status in statuses
})


def scan(obj):
    if isinstance(obj, dict):

        status = obj.get("test_status")

        if status in statuses:
            provider = (
                obj.get("provider")
                or obj.get("interface")
                or "Unknown"
            )

            counts[provider][status] += 1

        for value in obj.values():
            scan(value)

    elif isinstance(obj, list):
        for item in obj:
            scan(item)


scan(catalog)

# Print table
print()
print(
    f"{'Provider':<20}"
    f"{'Untested':>12}"
    f"{'Confirmed':>12}"
    f"{'Failed':>12}"
)
print("-" * 56)

totals = {status: 0 for status in statuses}

for provider in sorted(counts):
    row = counts[provider]

    print(
        f"{provider:<20}"
        f"{row['untested']:>12}"
        f"{row['confirmed']:>12}"
        f"{row['failed']:>12}"
    )

    for status in statuses:
        totals[status] += row[status]

print("-" * 56)

print(
    f"{'TOTAL':<20}"
    f"{totals['untested']:>12}"
    f"{totals['confirmed']:>12}"
    f"{totals['failed']:>12}"
)

print()

