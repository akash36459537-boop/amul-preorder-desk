"""Evaluate triage against the ground-truth labels.  python eval_triage.py [--with-rule]"""
import argparse
import csv
import os
from pathlib import Path

from app import triage

SEED_FILE = Path(__file__).resolve().parent / "seed_data" / "complaints.csv"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-rule", action="store_true", help="turn the extra rule on for this run")
    args = parser.parse_args()
    # The flag alone decides, so a leftover shell variable cannot change the baseline.
    os.environ["TRIAGE_EXTRA_RULE"] = "1" if args.with_rule else "0"

    with open(SEED_FILE, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    category_ok = priority_ok = both_ok = 0
    wrong_category = []
    for row in rows:
        result = triage.triage_complaint(row["text"])
        cat = result["category"] == row["true_category"]
        pri = result["priority"] == row["true_priority"]
        category_ok += cat
        priority_ok += pri
        both_ok += cat and pri
        if not cat:
            wrong_category.append(int(row["id"]))

    total = len(rows)
    print(f"mode: {'with rule' if args.with_rule else 'baseline (rule off)'}")
    print(f"category accuracy: {category_ok}/{total} ({round(category_ok / total, 4)})")
    print(f"priority accuracy: {priority_ok}/{total} ({round(priority_ok / total, 4)})")
    print(f"both right: {both_ok}/{total}")
    print(f"wrong category ids: {wrong_category}")


if __name__ == "__main__":
    main()
