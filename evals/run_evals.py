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
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))

from scorers import error_result, score_output, summarize_runs  # noqa: E402

DEFAULT_DATASET = ROOT / "evals" / "dataset.json"
MAX_RATE_LIMIT_WAIT = 120  # seconds; a longer wait means a daily limit, so fail fast instead


def _use_utf8_output() -> None:
    """Model text can contain characters (e.g. non-breaking hyphens) that Windows' default console
    encoding cannot print. Switch stdout to UTF-8 so printing never crashes the script."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def load_dataset(path) -> list:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def retry_after_seconds(message: str):
    """Read 'try again in 3.5s' or '1m7.2s' from a rate-limit message (plus 1s margin), else None."""
    m = re.search(r"try again in (?:(\d+)m)?(\d+(?:\.\d+)?)s", message)
    if not m:
        return None
    return int(m.group(1) or 0) * 60 + float(m.group(2)) + 1


def call_with_retry(generate_fn, requirement, retries=4, backoff=20.0, sleep=time.sleep):
    """Call the generator, waiting and retrying when the API rate-limits us (HTTP 429).

    Groq's limit is per minute, so the wait must be long enough for the window to clear.
    """
    for attempt in range(retries + 1):
        try:
            return generate_fn(requirement)
        except RuntimeError as e:
            if "429" in str(e) and attempt < retries:
                wait = retry_after_seconds(str(e)) or backoff * (attempt + 1)
                if wait > MAX_RATE_LIMIT_WAIT:
                    raise
                sleep(wait)
                continue
            raise


def is_infra_error(e: Exception) -> bool:
    """API/network problems say nothing about model quality; invalid JSON does."""
    return isinstance(e, OSError) or (isinstance(e, RuntimeError) and str(e).startswith("API error"))


def crash_details(cases: dict) -> dict:
    """Count runs that produced nothing to score, split into skipped (API) and crashed (model)."""
    out = {"skipped_runs": 0, "crashed_runs": 0, "first_skip_error": None, "first_error": None}
    for case in cases.values():
        for run in case["runs"]:
            check = run["checks"][0]
            if check["name"] != "generated_valid_output":
                continue
            if run.get("infra_error"):
                out["skipped_runs"] += 1
                out["first_skip_error"] = out["first_skip_error"] or check["detail"]
            else:
                out["crashed_runs"] += 1
                out["first_error"] = out["first_error"] or check["detail"]
    return out


def summarize_cases(cases: dict) -> dict:
    """Overall score across cases that had at least one scorable run, plus error counts."""
    scored = [c for c in cases.values() if c.get("scored_runs", 1) > 0]
    return {
        "mean_score": statistics.mean(c["mean_score"] for c in scored) if scored else 0.0,
        "pass_rate": statistics.mean(c["pass_rate"] for c in scored) if scored else 0.0,
        **crash_details(cases),
    }


def evaluate(dataset, generate_fn, runs=3, pause=0.0, sleep=time.sleep, model=None, on_progress=None) -> dict:
    """Run the full eval and return a results dict (JSON-serialisable).

    on_progress(case_id, run_index, runs, result, cases_so_far) is called after every run.
    """
    cases = {}
    for spec in dataset:
        run_results = []
        for i in range(runs):
            try:
                output = call_with_retry(generate_fn, spec["requirement"], sleep=sleep)
                result = score_output(output, spec)
                result["output"] = output  # kept so failures can be inspected by hand
            except Exception as e:  # a failed run must not crash the whole eval
                result = error_result(f"{type(e).__name__}: {str(e)[:200]}", full_error=str(e),
                                      infra=is_infra_error(e))
            run_results.append(result)
            if on_progress:
                on_progress(spec["id"], i, runs, result, {**cases, spec["id"]: {"runs": run_results}})
            if pause:
                sleep(pause)
        cases[spec["id"]] = {"runs": run_results, **summarize_runs(run_results)}

    return {
        "meta": {
            "model": model,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "runs_per_case": runs,
            "cases": len(dataset),
        },
        "summary": summarize_cases(cases),
        "cases": cases,
    }


def compare(current: dict, baseline: dict, max_drop: float) -> dict:
    """Compare two result sets. A case regresses if its mean score fell by more than max_drop."""
    rows, regressions = [], []
    for case_id, cur in current["cases"].items():
        base = baseline["cases"].get(case_id)
        if base is None or cur.get("scored_runs", 1) == 0 or base.get("scored_runs", 1) == 0:
            continue
        delta = cur["mean_score"] - base["mean_score"]
        rows.append({"case": case_id, "baseline": base["mean_score"], "current": cur["mean_score"], "delta": delta})
        if delta < -max_drop:
            regressions.append(case_id)
    overall = current["summary"]["mean_score"] - baseline["summary"]["mean_score"]
    return {"rows": rows, "regressions": regressions, "overall_delta": overall}


def failed_checks(case: dict) -> dict:
    """How many of the runs failed each check (for the report). Skipped runs are not counted."""
    counts = {}
    for run in case["runs"]:
        if run.get("infra_error"):
            continue
        for c in run["checks"]:
            if not c["passed"]:
                counts[c["name"]] = counts.get(c["name"], 0) + 1
    return counts


def print_report(results: dict, comparison: dict = None) -> None:
    runs = results["meta"]["runs_per_case"]
    model = results["meta"].get("model")
    total = results["meta"]["cases"] * runs
    summary = results["summary"]
    print(f"\nEval results  ({results['meta']['cases']} cases x {runs} runs)" + (f"  model: {model}" if model else ""))
    print("=" * 64)
    if summary.get("skipped_runs"):
        print(f"WARNING: {summary['skipped_runs']} of {total} runs were skipped because of an API error")
        print("(not model quality). They are excluded from the scores. First error:")
        print(f"  {summary['first_skip_error']}\n")
    if summary.get("crashed_runs"):
        print(f"WARNING: {summary['crashed_runs']} of {total} runs returned unusable output (e.g. invalid JSON)")
        print("and count as 0 in the scores. First error:")
        print(f"  {summary['first_error']}\n")

    print(f"{'case':<24}{'scored':>8}{'pass rate':>10}{'mean score':>12}{'stdev':>8}")
    for case_id, c in results["cases"].items():
        scored = f"{c.get('scored_runs', runs)}/{runs}"
        print(f"{case_id:<24}{scored:>8}{c['pass_rate']:>10.0%}{c['mean_score']:>12.2f}{c['stdev']:>8.2f}")
    print("-" * 64)
    print(f"{'OVERALL':<24}{'':>8}{summary['pass_rate']:>10.0%}{summary['mean_score']:>12.2f}")

    print("\nMost common failures")
    any_failure = False
    for case_id, c in results["cases"].items():
        for name, n in sorted(failed_checks(c).items(), key=lambda kv: -kv[1])[:3]:
            any_failure = True
            print(f"  {case_id}: {name}  (failed in {n}/{c.get('scored_runs', runs)} runs)")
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


def failure_messages(results: dict, comparison=None, fail_under=None) -> list:
    """Reasons this run should fail a CI check. An empty list means it passed.

    A run where nothing could be scored (for example a missing API key) must NOT pass silently.
    """
    runs = results["meta"]["runs_per_case"]
    scored = sum(c.get("scored_runs", runs) for c in results["cases"].values())
    messages = []
    if scored == 0:
        messages.append("no runs could be scored (see the skipped-run warning above)")
    if comparison and comparison["regressions"]:
        messages.append(f"regression in {', '.join(comparison['regressions'])}")
    if fail_under is not None and results["summary"]["mean_score"] < fail_under:
        messages.append(f"overall score {results['summary']['mean_score']:.2f} < {fail_under}")
    return messages


def make_progress(out_path: Path, runs: int, total_cases: int, meta: dict):
    """Print one line per run and keep a partial results file, so a stopped run is not lost."""
    done = {"n": 0}
    partial_path = out_path.with_name(out_path.stem + ".partial.json")

    def on_progress(case_id, run_index, _runs, result, cases_so_far):
        done["n"] += 1
        total = total_cases * runs
        if result.get("infra_error"):
            status = "skipped (API error)"
        elif result["checks"][0]["name"] == "generated_valid_output":
            status = "unusable output"
        else:
            status = f"score {result['score']:.2f}"
        print(f"[{done['n']}/{total}] {case_id} run {run_index + 1}/{runs}: {status}", flush=True)
        if run_index == runs - 1:
            partial = {"meta": {**meta, "partial": True}, "cases": {
                cid: {**c, **summarize_runs(c["runs"])} for cid, c in cases_so_far.items()}}
            partial_path.parent.mkdir(parents=True, exist_ok=True)
            partial_path.write_text(json.dumps(partial, indent=2), encoding="utf-8")

    return on_progress, partial_path


def main(argv=None) -> int:
    _use_utf8_output()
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

    out = Path(args.out) if args.out else ROOT / "evals" / "results" / (
        datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".json")
    meta = {"model": model, "runs_per_case": args.runs, "cases": len(dataset)}
    on_progress, partial_path = make_progress(out, args.runs, len(dataset), meta)

    results = evaluate(dataset, generate_fn, runs=args.runs, pause=pause, model=model, on_progress=on_progress)

    comparison = None
    if args.baseline:
        with open(args.baseline, encoding="utf-8") as f:
            comparison = compare(results, json.load(f), args.max_drop)
    print_report(results, comparison)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    if partial_path.exists():
        partial_path.unlink()
    print(f"\nSaved results to {out}")

    failures = failure_messages(results, comparison, args.fail_under)
    for message in failures:
        print(f"FAIL: {message}")
    exit_code = 1 if failures else 0
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
