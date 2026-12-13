"""Rule-based scorers for generated test cases.

Every check is deterministic code, so the same output always gets the same
score. No LLM is used as a judge here. Keyword matching is a deliberate,
simple approximation (see the README for its limits).
"""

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


def check_quality(output) -> Check:
    """Catch lazy output: vague expected results, one-step tests, duplicate titles."""
    problems = []
    titles = [tc["title"].strip().lower() for tc in output["test_cases"]]
    for t in sorted({t for t in titles if titles.count(t) > 1}):
        problems.append(f"duplicate title '{t}'")
    for tc in output["test_cases"]:
        result = tc["expected_result"].strip().lower()
        if len(result.split()) < 4:
            problems.append(f"{tc['id']}: expected result too short")
        elif any(p in result for p in VAGUE_PHRASES) and len(result.split()) < 8:
            problems.append(f"{tc['id']}: expected result is vague")
        if len(tc["steps"]) < 2:
            problems.append(f"{tc['id']}: fewer than 2 steps")
    return Check("quality", not problems, "; ".join(problems[:5]))


def _searchable_text(output) -> str:
    parts = []
    for tc in output["test_cases"]:
        parts.append(tc["title"])
        parts.append(tc["preconditions"])
        parts.extend(tc["steps"])
        parts.append(tc["expected_result"])
    parts.extend(output.get("regression_risks", []))
    return " ".join(parts).lower()


def check_scenario(output, scenario: dict) -> Check:
    """Does any test case mention the scenario a good answer must cover?"""
    text = _searchable_text(output)
    hit = next((k for k in scenario["keywords"] if k in text), None)
    name = f"scenario: {scenario['name']}"
    return Check(name, hit is not None, f"matched '{hit}'" if hit else "no keyword found")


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


def error_result(message: str) -> dict:
    """Result for a run where the generator crashed or returned invalid JSON."""
    return {
        "score": 0.0,
        "passed": False,
        "checks": [Check("generated_valid_output", False, message).to_dict()],
    }
