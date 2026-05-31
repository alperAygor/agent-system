#!/usr/bin/env python3
"""Reference data analysis script for sandbox execution."""

import os
from pathlib import Path

import pandas as pd

FACTORY_DATA = Path(os.environ.get("FACTORY_DATA", "/factory-data"))
UPLOADS = FACTORY_DATA / "uploads"
OUTPUT = FACTORY_DATA / "outputs" / "python"
OUTPUT.mkdir(parents=True, exist_ok=True)


def analyze_competition_data() -> dict:
    csv_files = list(UPLOADS.glob("*.csv"))
    if not csv_files:
        sample = {
            "segment": ["KOBİ", "Bireysel", "Kurumsal", "KOBİ", "Bireysel"],
            "loan_amount": [250000, 50000, 1200000, 180000, 75000],
            "approval_days": [14, 7, 21, 12, 5],
            "satisfaction": [3.2, 6.8, 5.1, 4.0, 7.2],
        }
        df = pd.DataFrame(sample)
        df.to_csv(UPLOADS / "competition_data.csv", index=False)
        csv_files = [UPLOADS / "competition_data.csv"]

    df = pd.read_csv(csv_files[0])
    summary = {
        "rows": len(df),
        "columns": list(df.columns),
        "numeric_means": df.select_dtypes("number").mean().round(2).to_dict(),
        "numeric_stds": df.select_dtypes("number").std().round(2).to_dict(),
    }

    if "approval_days" in df.columns:
        summary["avg_approval_days"] = round(df["approval_days"].mean(), 1)
    if "satisfaction" in df.columns:
        summary["avg_satisfaction"] = round(df["satisfaction"].mean(), 1)

    report_path = OUTPUT / "analysis_summary.json"
    import json
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    analyze_competition_data()
