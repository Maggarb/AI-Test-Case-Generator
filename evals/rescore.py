"""Re-score a saved results file with the current dataset and scorers (no API calls).

    py evals/rescore.py evals/results/<file>.json
    py evals/rescore.py evals/results/<file>.json --save evals/results/rescored.json
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

from scorers import score_output  # noqa: E402


def rescore(results: dict, dataset: list) -> dict:
    """Return a copy of `results` with every run that kept its output scored again."""
    specs = {c["id"]: c for c in dataset}
    new = json.loads(json.dumps(results))
    for case_id, case in new["cases"].items():
        if case_id not in specs:
            continue
        for i, run in enumerate(case["runs"]):
            if run.get("output"):
                fresh = score_output(run["output"], specs[case_id])
                fresh["output"] = run["output"]
                case["runs"][i] = fresh
        scores = [r["score"] for r in case["runs"]]
        case["mean_score"] = statistics.mean(scores)
        case["pass_rate"] = sum(r["passed"] for r in case["runs"]) / len(scores)
        case["stdev"] = statistics.pstdev(scores) if len(scores) > 1 else 0.0
    new["summary"]["mean_score"] = statistics.mean(c["mean_score"] for c in new["cases"].values())
    new["summary"]["pass_rate"] = statistics.mean(c["pass_rate"] for c in new["cases"].values())
    return new


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Re-score saved eval results offline.")
    p.add_argument("results_file")
    p.add_argument("--dataset", default=str(ROOT / "evals" / "dataset.json"))
    p.add_argument("--save", help="write the re-scored results here")
    args = p.parse_args(argv)

    with open(args.results_file, encoding="utf-8") as f:
        old = json.load(f)
    with open(args.dataset, encoding="utf-8") as f:
        dataset = json.load(f)
    new = rescore(old, dataset)

    print(f"\n{'case':<24}{'before':>8}{'after':>8}")
    for case_id, case in new["cases"].items():
        before = old["cases"][case_id]["mean_score"]
        flag = "" if abs(case["mean_score"] - before) < 1e-9 else "  <- changed"
        print(f"{case_id:<24}{before:>8.2f}{case['mean_score']:>8.2f}{flag}")
    print(f"{'OVERALL':<24}{old['summary']['mean_score']:>8.2f}{new['summary']['mean_score']:>8.2f}")
    if args.save:
        Path(args.save).write_text(json.dumps(new, indent=2), encoding="utf-8")
        print(f"\nSaved to {args.save}")


if __name__ == "__main__":
    main()
