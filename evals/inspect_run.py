"""Look at one case from a saved eval run: which checks failed and what the model wrote.

    py evals/inspect_run.py evals/results/<file>.json search
    py evals/inspect_run.py evals/results/<file>.json search --run 1 --full
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Inspect one case from an eval results file.")
    p.add_argument("results_file")
    p.add_argument("case_id")
    p.add_argument("--run", type=int, default=0, help="which run (0 = first)")
    p.add_argument("--full", action="store_true", help="print steps and expected results too")
    args = p.parse_args(argv)

    with open(args.results_file, encoding="utf-8") as f:
        data = json.load(f)
    run = data["cases"][args.case_id]["runs"][args.run]

    print(f"\nCase: {args.case_id}   run: {args.run}   score: {run['score']:.2f}")
    print("\nFailed checks:")
    failed = [c for c in run["checks"] if not c["passed"]]
    for c in failed:
        print(f"  - {c['name']}: {c['detail']}")
    if not failed:
        print("  none")

    output = run.get("output")
    if not output:
        full = run.get("error_full")
        if full:
            from debug_crash import error_context
            ctx = error_context(full)
            if ctx:
                print(f"\nThe run crashed. Text around character {ctx[0]}:\n{'-' * 60}\n{ctx[1]}\n{'-' * 60}")
            else:
                print(f"\nThe run crashed:\n{full[:600]}")
        else:
            print("\n(no model output saved for this run)")
        return
    print(f"\nModel wrote {len(output['test_cases'])} test cases:")
    for tc in output["test_cases"]:
        print(f"\n[{tc['id']}] {tc['title']}  ({tc['category']})")
        if args.full:
            for i, step in enumerate(tc["steps"], 1):
                print(f"    {i}. {step}")
            print(f"    Expected: {tc['expected_result']}")


if __name__ == "__main__":
    main()
