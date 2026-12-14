"""Rule-based scorers for generated test cases.

Every check is deterministic code, so the same output always gets the same
score. No LLM is used as a judge here. Keyword matching is a deliberate,
simple approximation (see the README for its limits).
"""

import re
import statistics
from dataclasses import dataclass, asdict

ALLOWED_CATEGORIES = {"positive", "negative", "edge_case"}
ALLOWED_PRIORITIES = {"high", "medium", "low"}
REQUIRED_TC_FIELDS = {
    "id": str,
    "category": str,
    "title": str,
    "preconditions": str,
    "steps": list,
    "expected_result": str,
    "priority": str,
}
VAGUE_PHRASES = (
    "works correctly",
    "works as expected",
    "works properly",
    "should work",
    "behaves correctly",
    "is successful",
)


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def check_schema(output) -> Check:
    """Is the output shaped exactly like the prompt asked for?"""
    if not isinstance(output, dict):
        return Check("schema", False, "output is not a JSON object")
    if not isinstance(output.get("feature"), str) or not output["feature"].strip():
        return Check("schema", False, "missing or empty 'feature'")
    cases = output.get("test_cases")
    if not isinstance(cases, list) or not cases:
        return Check("schema", False, "'test_cases' missing or empty")
    risks = output.get("regression_risks")
    if not isinstance(risks, list) or not all(isinstance(r, str) for r in risks):
        return Check("schema", False, "'regression_risks' missing or not a list of strings")

    for i, tc in enumerate(cases):
        if not isinstance(tc, dict):
            return Check("schema", False, f"test case {i} is not an object")
        for field, expected_type in REQUIRED_TC_FIELDS.items():
            if not isinstance(tc.get(field), expected_type):
                return Check("schema", False, f"test case {i}: '{field}' missing or wrong type")
        if tc["category"] not in ALLOWED_CATEGORIES:
            return Check("schema", False, f"test case {i}: bad category '{tc['category']}'")
        if tc["priority"] not in ALLOWED_PRIORITIES:
            return Check("schema", False, f"test case {i}: bad priority '{tc['priority']}'")
        if not tc["steps"] or not all(isinstance(s, str) and s.strip() for s in tc["steps"]):
            return Check("schema", False, f"test case {i}: steps empty or contain blanks")
    return Check("schema", True)


def check_unique_ids(output) -> Check:
    ids = [tc["id"] for tc in output["test_cases"]]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    return Check("unique_ids", not dupes, f"duplicate ids: {dupes}" if dupes else "")


def check_min_cases(output, minimum: int) -> Check:
    n = len(output["test_cases"])
    return Check("min_cases", n >= minimum, f"{n} cases, expected at least {minimum}")


def check_category_coverage(output) -> Check:
    present = {tc["category"] for tc in output["test_cases"]}
    missing = sorted(ALLOWED_CATEGORIES - present)
    return Check("category_coverage", not missing, f"missing categories: {missing}" if missing else "")


VAGUE_SINGLE_WORDS = {"works", "ok", "okay", "success", "successful", "pass", "passes", "fine", "done"}


def check_quality(output) -> Check:
    """Catch lazy output: vague expected results, one-step tests, duplicate titles.

    A short but specific result such as "Login succeeds" is fine. What is flagged is a result
    that says almost nothing ("works", "ok") or a stock phrase like "works as expected".
    """
    problems = []
    titles = [tc["title"].strip().lower() for tc in output["test_cases"]]
    for t in sorted({t for t in titles if titles.count(t) > 1}):
        problems.append(f"duplicate title '{t}'")
    for tc in output["test_cases"]:
        result = tc["expected_result"].strip().lower().rstrip(".!")
        words = result.split()
        if len(words) < 2 or result in VAGUE_SINGLE_WORDS:
            problems.append(f"{tc['id']}: expected result says too little ('{tc['expected_result']}')")
        elif any(p in result for p in VAGUE_PHRASES) and len(words) < 8:
            problems.append(f"{tc['id']}: expected result is vague")
        if len(tc["steps"]) < 2:
            problems.append(f"{tc['id']}: fewer than 2 steps")
    return Check("quality", not problems, "; ".join(problems[:5]))


def _case_text(tc: dict) -> str:
    return " ".join([tc["title"], tc["preconditions"], *tc["steps"], tc["expected_result"]]).lower()


def _scenario_hit(text: str, scenario: dict):
    """Return what matched in this one test case's text, or None."""
    for keyword in scenario.get("keywords", []):
        if keyword in text:
            return keyword
    for pattern in scenario.get("patterns", []):
        match = re.search(pattern, text)
        if match:
            return match.group(0)
    all_of = scenario.get("all_of")
    if all_of and all(re.search(p, text) for p in all_of):
        return " + ".join(all_of)
    return None


def check_scenario(output, scenario: dict) -> Check:
    """Does one test case cover the scenario a good answer must include?

    A scenario can list plain `keywords` (substring), regex `patterns` (tolerate extra words), and
    `all_of` (every regex must match within the SAME test case). Matching is per test case, so words
    scattered across different tests do not count as coverage.
    """
    hit = None
    for tc in output["test_cases"]:
        hit = _scenario_hit(_case_text(tc), scenario)
        if hit:
            break
    name = f"scenario: {scenario['name']}"
    return Check(name, hit is not None, f"matched '{hit}'" if hit else "no matching test case")


def score_output(output, spec: dict) -> dict:
    """Run all checks for one generated output against its dataset spec."""
    schema = check_schema(output)
    if not schema.passed:
        # Nothing else can be judged on malformed output.
        return {"score": 0.0, "passed": False, "checks": [schema.to_dict()]}

    checks = [
        schema,
        check_unique_ids(output),
        check_min_cases(output, spec.get("min_cases", 6)),
        check_category_coverage(output),
        check_quality(output),
    ]
    checks += [check_scenario(output, s) for s in spec.get("required_scenarios", [])]

    passed_count = sum(c.passed for c in checks)
    return {
        "score": passed_count / len(checks),
        "passed": passed_count == len(checks),
        "checks": [c.to_dict() for c in checks],
    }


def error_result(message: str, full_error: str = None, infra: bool = False) -> dict:
    """Result for a run that produced nothing to score.

    infra=True marks API or network problems (rate limit, bad key, unknown model). They say nothing
    about model quality, so they are excluded from the scores. Invalid JSON is NOT infra: it is a
    model failure and counts as a score of 0.
    """
    return {
        "score": 0.0,
        "passed": False,
        "checks": [Check("generated_valid_output", False, message).to_dict()],
        "error_full": full_error or message,
        "infra_error": infra,
    }


def summarize_runs(runs: list) -> dict:
    """Pass rate, mean score and spread over the runs that could be scored."""
    scored = [r for r in runs if not r.get("infra_error")]
    skipped = len(runs) - len(scored)
    if not scored:
        return {"pass_rate": 0.0, "mean_score": 0.0, "stdev": 0.0, "scored_runs": 0, "skipped_runs": skipped}
    scores = [r["score"] for r in scored]
    return {
        "pass_rate": sum(r["passed"] for r in scored) / len(scored),
        "mean_score": statistics.mean(scores),
        "stdev": statistics.pstdev(scores) if len(scores) > 1 else 0.0,
        "scored_runs": len(scored),
        "skipped_runs": skipped,
    }
