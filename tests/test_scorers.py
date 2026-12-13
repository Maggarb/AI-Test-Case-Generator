import copy

from scorers import (
    check_category_coverage,
    check_quality,
    check_schema,
    check_scenario,
    check_unique_ids,
    error_result,
    score_output,
)


def test_good_output_passes_every_check(good_output, password_spec):
    result = score_output(good_output, password_spec)
    failed = [c for c in result["checks"] if not c["passed"]]
    assert failed == []
    assert result["passed"] is True
    assert result["score"] == 1.0


def test_schema_rejects_non_dict():
    assert not check_schema(["not", "a", "dict"]).passed


def test_schema_rejects_missing_field(good_output):
    del good_output["test_cases"][0]["expected_result"]
    check = check_schema(good_output)
    assert not check.passed
    assert "expected_result" in check.detail


def test_schema_rejects_bad_category(good_output):
    good_output["test_cases"][0]["category"] = "happy"
    assert not check_schema(good_output).passed


def test_schema_rejects_blank_steps(good_output):
    good_output["test_cases"][0]["steps"] = ["open page", "  "]
    assert not check_schema(good_output).passed


def test_malformed_output_scores_zero(password_spec):
    result = score_output({"feature": "x"}, password_spec)
    assert result["score"] == 0.0
    assert result["passed"] is False
    assert len(result["checks"]) == 1  # only the schema check is reported


def test_duplicate_ids_detected(good_output):
    good_output["test_cases"][1]["id"] = good_output["test_cases"][0]["id"]
    assert not check_unique_ids(good_output).passed


def test_missing_category_detected(good_output):
    for tc in good_output["test_cases"]:
        if tc["category"] == "edge_case":
            tc["category"] = "positive"
    check = check_category_coverage(good_output)
    assert not check.passed
    assert "edge_case" in check.detail


def test_vague_expected_result_detected(good_output):
    good_output["test_cases"][0]["expected_result"] = "Works as expected"
    assert not check_quality(good_output).passed


def test_one_step_case_detected(good_output):
    good_output["test_cases"][0]["steps"] = ["Do everything"]
    assert not check_quality(good_output).passed


def test_duplicate_titles_detected(good_output):
    good_output["test_cases"][1]["title"] = good_output["test_cases"][0]["title"].upper()
    assert not check_quality(good_output).passed


def test_scenario_found_case_insensitively(good_output):
    scenario = {"name": "expired link", "keywords": ["expired"]}
    assert check_scenario(good_output, scenario).passed


def test_scenario_missing_when_no_keyword_matches(good_output):
    scenario = {"name": "captcha", "keywords": ["captcha", "recaptcha"]}
    assert not check_scenario(good_output, scenario).passed


def test_removing_a_scenario_lowers_the_score(good_output, password_spec):
    """The scorer must notice when an important case is dropped."""
    worse = copy.deepcopy(good_output)
    worse["test_cases"] = [
        tc for tc in worse["test_cases"] if "expired" not in tc["title"].lower()
    ]
    full = score_output(good_output, password_spec)
    reduced = score_output(worse, password_spec)
    assert reduced["score"] < full["score"]
    failed = {c["name"] for c in reduced["checks"] if not c["passed"]}
    assert "scenario: expired link" in failed


def test_too_few_cases_fails_min_cases(good_output, password_spec):
    good_output["test_cases"] = good_output["test_cases"][:3]
    result = score_output(good_output, password_spec)
    assert "min_cases" in {c["name"] for c in result["checks"] if not c["passed"]}


def test_error_result_is_a_failed_run():
    r = error_result("boom")
    assert r["score"] == 0.0 and r["passed"] is False
