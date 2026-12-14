"""Re-score a saved results file with the current dataset and scorers (no API calls).

    py evals/rescore.py evals/results/<file>.json
    py evals/rescore.py evals/results/<file>.json --save evals/results/rescored.json
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

from run_evals import summarize_cases  # noqa: E402
from scorers import score_output, summarize_runs  # noqa: E402


def _use_utf8_output() -> None:
    """Model text can contain characters (e.g. non-breaking hyphens) that Windows' default console
    encoding cannot print. Switch stdout to UTF-8 so printing never crashes the script."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _is_old_api_error(run: dict) -> bool:
    """Runs saved before API errors were tracked: spot them from the stored error text."""
    if run.get("infra_error") is not None or run["checks"][0]["name"] != "generated_valid_output":
        return False
    text = run.get("error_full") or run["checks"][0].get("detail", "")
    return text.startswith("API error") or text.startswith("RuntimeError: API error")


def rescore(results: dict, dataset: list) -> dict:
    """Return a copy of `results` with every run that kept its output scored again."""
    specs = {c["id"]: c for c in dataset}
    new = json.loads(json.dumps(results))
    for case_id, case in new["cases"].items():
        if case_id not in specs:
            continue
        for i, run in enumerate(case["runs"]):
            if _is_old_api_error(run):
                run["infra_error"] = True  # a rate limit or bad key, not a model failure
            elif run.get("output"):
                fresh = score_output(run["output"], specs[case_id])
                fresh["output"] = run["output"]
                case["runs"][i] = fresh
        case.update(summarize_runs(case["runs"]))
    new["summary"].update(summarize_cases(new["cases"]))
    return new


def main(argv=None) -> None:
    _use_utf8_output()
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
