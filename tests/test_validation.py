import copy

from validation import find_problem

GOOD = {
    "feature": "x",
    "test_cases": [{"id": "TC-001", "category": "negative", "title": "t", "preconditions": "p",
                    "steps": ["a", "b"], "expected_result": "An error is shown", "priority": "high"}],
    "regression_risks": ["r"],
}


def test_valid_output_has_no_problem():
    assert find_problem(GOOD) is None


def test_reports_invented_category():
    bad = copy.deepcopy(GOOD)
    bad["test_cases"][0]["category"] = "regression_risk"
    assert find_problem(bad) == "test case 0: bad category 'regression_risk'"


def test_reports_bad_priority_missing_field_and_wrong_type():
    for mutate, expected in [
        (lambda o: o["test_cases"][0].update(priority="urgent"), "bad priority"),
        (lambda o: o["test_cases"][0].pop("title"), "'title' missing"),
        (lambda o: o["test_cases"][0].update(steps="not a list"), "'steps' missing or wrong type"),
        (lambda o: o["test_cases"][0].update(steps=["ok", " "]), "steps empty"),
        (lambda o: o.update(regression_risks="none"), "regression_risks"),
        (lambda o: o.update(test_cases=[]), "test_cases"),
    ]:
        bad = copy.deepcopy(GOOD)
        mutate(bad)
        assert expected in find_problem(bad), expected


def test_non_object_output():
    assert find_problem(["a"]) == "output is not a JSON object"
