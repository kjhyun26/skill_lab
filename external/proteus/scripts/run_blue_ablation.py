#!/usr/bin/env python3
"""Run the synthetic blue-team ablation experiment."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from evaluation import run_blue_ablation_experiment


def main() -> int:
    output_dir = ROOT / "outputs" / "reports"
    rows = run_blue_ablation_experiment(output_dir)
    for row in rows:
        config = str(row["config"])
        precision = float(row["precision"])
        recall = float(row["recall"])
        f1 = float(row["f1"])
        fpr = float(row["fpr"])
        guidance_recall = float(row["guidance_recall"])
        message = (
            f"{config}: precision={precision:.4f} recall={recall:.4f} "
            f"f1={f1:.4f} fpr={fpr:.4f} guidance_recall={guidance_recall:.4f}"
        )
        print(message)
    print(f"wrote {output_dir / 'blue_ablation_results.json'}")
    print(f"wrote {output_dir / 'blue_ablation_results.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
