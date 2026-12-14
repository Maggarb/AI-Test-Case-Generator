"""Eval runner for the AI Test Case Generator.

Runs every requirement in dataset.json through the generator several times,
scores each output with the rule-based scorers, and reports pass rates plus
how much the results vary between runs.

Examples
--------
    python evals/run_evals.py --runs 3
    python evals/run_evals.py --runs 3 --baseline evals/baseline.json --max-drop 0.10
    python evals/run_evals.py --mock          # no API key needed (pipeline smoke test)
"""

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))

from scorers import error_result, score_output  # noqa: E402

DEFAULT_DATASET = ROOT / "evals" / "dataset.json"


def load_dataset(path) -> list:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def call_with_retry(generate_fn, requirement, retries=3, backoff=5.0, sleep=time.sleep):
    """Call the generator, retrying when the API rate-limits us (HTTP 429)."""
    for attempt in range(retries + 1):
        try:
            return generate_fn(requirement)
        except RuntimeError as e:
            if "429" in str(e) and attempt < retries:
                sleep(backoff * (attempt + 1))
                continue
            raise


def crash_details(cases: dict) -> tuple:
    """Count runs that crashed before they could be scored, and return the first error text."""
    crashed, first_error = 0, None
    for case in cases.values():
        for run in case["runs"]:
            check = run["checks"][0]
            if check["name"] == "generated_valid_output":
                crashed += 1
                first_error = first_error or check["detail"]
    return crashed, first_error


def evaluate(dataset, generate_fn, runs=3, pause=0.0, sleep=time.sleep, model=None) -> dict:
    """Run the full eval and return a results dict (JSON-serialisable)."""
    cases = {}
    for spec in dataset:
        run_results = []
        for _ in range(runs):
            try:
                output = call_with_retry(generate_fn, spec["requirement"], sleep=sleep)
                result = score_output(output, spec)
                result["output"] = output  # kept so failures can be inspected by hand
            except Exception as e:  # a crash is a failed run, not a crashed eval
                result = error_result(f"{type(e).__name__}: {str(e)[:200]}", full_error=str(e))
            run_results.append(result)
            if pause:
                sleep(pause)

        scores = [r["score"] for r in run_results]
        cases[spec["id"]] = {
            "runs": run_results,
            "pass_rate": sum(r["passed"] for r in run_results) / runs,
            "mean_score": statistics.mean(scores),
            "stdev": statistics.pstdev(scores) if runs > 1 else 0.0,
        }

    all_scores = [c["mean_score"] for c in cases.values()]
    crashed, first_error = crash_details(cases)
    return {
        "meta": {
            "model": model,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "runs_per_case": runs,
            "cases": len(dataset),
        },
        "summary": {
            "mean_score": statistics.mean(all_scores),
            "pass_rate": statistics.mean(c["pass_rate"] for c in cases.values()),
            "crashed_runs": crashed,
            "first_error": first_error,
        },
        "cases": cases,
    }


def compare(current: dict, baseline: dict, max_drop: float) -> dict:
    """Compare two result sets. A case regresses if its mean score fell by more than max_drop."""
    rows, regressions = [], []
    for case_id, cur in current["cases"].items():
        base = baseline["cases"].get(case_id)
        if base is None:
            continue
        delta = cur["mean_score"] - base["mean_score"]
        rows.append({"case": case_id, "baseline": base["mean_score"], "current": cur["mean_score"], "delta": delta})
        if delta < -max_drop:
            regressions.append(case_id)
    overall = current["summary"]["mean_score"] - baseline["summary"]["mean_score"]
    return {"rows": rows, "regressions": regressions, "overall_delta": overall}


def failed_checks(case: dict) -> dict:
    """How many of the runs failed each check (for the report)."""
    counts = {}
    for run in case["runs"]:
        for c in run["checks"]:
            if not c["passed"]:
                counts[c["name"]] = counts.get(c["name"], 0) + 1
    return counts


def print_report(results: dict, comparison: dict = None) -> None:
    runs = results["meta"]["runs_per_case"]
    model = results["meta"].get("model")
    print(f"\nEval results  ({results['meta']['cases']} cases x {runs} runs)" + (f"  model: {model}" if model else ""))
    print("=" * 64)
    crashed = results["summary"].get("crashed_runs", 0)
    if crashed:
        total = results["meta"]["cases"] * runs
        print(f"WARNING: {crashed} of {total} runs crashed before scoring, so those scores reflect")
        print("an error, not model quality. First error:")
        print(f"  {results['summary']['first_error']}\n")
    print(f"{'case':<24}{'pass rate':>10}{'mean score':>12}{'stdev':>8}")
    for case_id, c in results["cases"].items():
        print(f"{case_id:<24}{c['pass_rate']:>10.0%}{c['mean_score']:>12.2f}{c['stdev']:>8.2f}")
    s = results["summary"]
    print("-" * 64)
    print(f"{'OVERALL':<24}{s['pass_rate']:>10.0%}{s['mean_score']:>12.2f}")

    print("\nMost common failures")
    any_failure = False
    for case_id, c in results["cases"].items():
        for name, n in sorted(failed_checks(c).items(), key=lambda kv: -kv[1])[:3]:
            any_failure = True
            print(f"  {case_id}: {name}  (failed in {n}/{runs} runs)")
    if not any_failure:
        print("  none")

    if comparison:
        print("\nChange vs baseline")
        for r in comparison["rows"]:
            flag = "  <-- REGRESSION" if r["case"] in comparison["regressions"] else ""
            print(f"  {r['case']:<24}{r['baseline']:.2f} -> {r['current']:.2f}  ({r['delta']:+.2f}){flag}")
        print(f"  overall: {comparison['overall_delta']:+.2f}")


def mock_generate(_requirement: str) -> dict:
    """Fixed, valid-but-generic output. Lets the pipeline run without an API key.

    It is intentionally mediocre, so scenario checks fail: that shows the harness
    can tell a generic answer from a thorough one.
    """
    return {
        "feature": "Mock feature",
        "test_cases": [
            {"id": "TC-001", "category": "positive", "title": "Happy path",
             "preconditions": "User is logged in",
             "steps": ["Open the page", "Submit valid data"],
             "expected_result": "The system accepts the input and shows a confirmation",
             "priority": "high"},
            {"id": "TC-002", "category": "negative", "title": "Empty input",
             "preconditions": "User is logged in",
             "steps": ["Open the page", "Submit empty data"],
             "expected_result": "The system rejects the input with an error message",
             "priority": "medium"},
            {"id": "TC-003", "category": "edge_case", "title": "Very long input",
             "preconditions": "User is logged in",
             "steps": ["Open the page", "Submit extremely long data"],
             "expected_result": "The system handles the long input without crashing",
             "priority": "low"},
        ],
        "regression_risks": ["Existing forms"],
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Evaluate the AI Test Case Generator.")
    p.add_argument("--dataset", default=str(DEFAULT_DATASET))
    p.add_argument("--runs", type=int, default=3, help="runs per case (to measure noise)")
    p.add_argument("--pause", type=float, default=25.0, help="seconds between API calls (free-tier token limits)")
    p.add_argument("--only", help="comma-separated case ids to run, e.g. search,file_upload")
    p.add_argument("--out", help="save results JSON here (default: evals/results/<timestamp>.json)")
    p.add_argument("--baseline", help="results JSON to compare against")
    p.add_argument("--max-drop", type=float, default=0.10, help="allowed drop in a case's mean score")
    p.add_argument("--fail-under", type=float, help="exit 1 if overall mean score is below this")
    p.add_argument("--mock", action="store_true", help="use a fixed fake generator (no API key)")
    args = p.parse_args(argv)

    if args.mock:
        generate_fn, pause, model = mock_generate, 0.0, "mock"
    else:
        from generator import MODEL, generate_test_cases
        generate_fn, pause, model = generate_test_cases, args.pause, MODEL

    dataset = load_dataset(args.dataset)
    if args.only:
        wanted = {c.strip() for c in args.only.split(",")}
        unknown = wanted - {c["id"] for c in dataset}
        if unknown:
            p.error(f"unknown case id(s): {', '.join(sorted(unknown))}")
        dataset = [c for c in dataset if c["id"] in wanted]

    results = evaluate(dataset, generate_fn, runs=args.runs, pause=pause, model=model)

    comparison = None
    if args.baseline:
        with open(args.baseline, encoding="utf-8") as f:
            comparison = compare(results, json.load(f), args.max_drop)
    print_report(results, comparison)

    out = Path(args.out) if args.out else ROOT / "evals" / "results" / (
        datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved results to {out}")

    exit_code = 0
    if comparison and comparison["regressions"]:
        print(f"FAIL: regression in {', '.join(comparison['regressions'])}")
        exit_code = 1
    if args.fail_under is not None and results["summary"]["mean_score"] < args.fail_under:
        print(f"FAIL: overall score {results['summary']['mean_score']:.2f} < {args.fail_under}")
        exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
