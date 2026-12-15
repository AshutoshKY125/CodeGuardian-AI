"""Precision / recall / F1 of a scan against evaluation/ground_truth.csv.

Match rule: same file_path, line ranges overlap (+-3 lines), same category; one-to-one.
Usage:  python -m evaluation.evaluate reports_out/scan_<id>.json [--variant name]
(Full version with severity accuracy, CI exit codes and experiment summaries: see the
Phase 13 skill 2 study guide.)
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
TOL = 3


def load_truth(path: Path = HERE / "ground_truth.csv") -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [
            r | {"start_line": int(r["start_line"]), "end_line": int(r["end_line"])}
            for r in csv.DictReader(fh)
        ]


def matches(f: dict, g: dict) -> bool:
    return (
        f["file_path"] == g["file_path"]
        and f["category"] == g["category"]
        and f["start_line"] <= g["end_line"] + TOL
        and g["start_line"] <= f["end_line"] + TOL
    )


def evaluate(findings: list[dict], truth: list[dict]) -> dict:
    used: set[int] = set()
    tp, sev_ok, missed = 0, 0, []
    for g in truth:
        hit = next((i for i, f in enumerate(findings) if i not in used and matches(f, g)), None)
        if hit is None:
            missed.append(g["id"])
            continue
        used.add(hit)
        tp += 1
        sev_ok += findings[hit]["severity"] == g["severity"]
    fp = len(findings) - len(used)
    precision = tp / len(findings) if findings else 0.0
    recall = tp / len(truth) if truth else 0.0
    vt = [g for g in truth if g["category"] == "vulnerability"]
    vuln_recall = sum(g["id"] not in missed for g in vt) / len(vt) if vt else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp, "fp": fp, "fn": len(missed), "precision": round(precision, 3), "recall": round(recall, 3),
        "vuln_recall": round(vuln_recall, 3), "f1": round(f1, 3),
        "severity_accuracy": round(sev_ok / tp, 3) if tp else 0.0, "missed": missed,
        "false_positives": [f"{f['file_path']}:{f['start_line']} {f['category']} {f.get('rule_id')}"
                            for i, f in enumerate(findings) if i not in used],
    }  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scan_json")
    ap.add_argument("--variant", default="default")
    a = ap.parse_args()
    data = json.loads(Path(a.scan_json).read_text(encoding="utf-8"))
    findings = data["findings"] if isinstance(data, dict) else data
    findings = [f.get("finding", f) for f in findings]  # accepts ScanResult or Report JSON
    result = evaluate(findings, load_truth())
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"{date.today()}_{a.variant}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with (out / "summary.csv").open("a", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerow(
            [date.today(), a.variant, result["precision"], result["recall"], result["f1"]]
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
