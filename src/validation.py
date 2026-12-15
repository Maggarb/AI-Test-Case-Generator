"""Structure checks for the model's output.

Used in two places: the generator validates every answer and retries when it is malformed, and the
eval scorer reports the same problems. Keeping one definition means the product and the eval agree on
what a valid answer is.
"""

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


def find_problem(output):
    """Return a short description of the first structural problem, or None if the output is valid."""
    if not isinstance(output, dict):
        return "output is not a JSON object"
    if not isinstance(output.get("feature"), str) or not output["feature"].strip():
        return "missing or empty 'feature'"
    cases = output.get("test_cases")
    if not isinstance(cases, list) or not cases:
        return "'test_cases' missing or empty"
    risks = output.get("regression_risks")
    if not isinstance(risks, list) or not all(isinstance(r, str) for r in risks):
        return "'regression_risks' missing or not a list of strings"

    for i, tc in enumerate(cases):
        if not isinstance(tc, dict):
            return f"test case {i} is not an object"
        for field, expected_type in REQUIRED_TC_FIELDS.items():
            if not isinstance(tc.get(field), expected_type):
                return f"test case {i}: '{field}' missing or wrong type"
        if tc["category"] not in ALLOWED_CATEGORIES:
            return f"test case {i}: bad category '{tc['category']}'"
        if tc["priority"] not in ALLOWED_PRIORITIES:
            return f"test case {i}: bad priority '{tc['priority']}'"
        if not tc["steps"] or not all(isinstance(s, str) and s.strip() for s in tc["steps"]):
            return f"test case {i}: steps empty or contain blanks"
    return None
