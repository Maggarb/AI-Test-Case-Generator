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


def _output_with(*expected_results):
    from conftest import make_case
    cases = [make_case(i + 1, "positive", f"Case {i}", ["step one", "step two"], text)
             for i, text in enumerate(expected_results)]
    return {"feature": "x", "test_cases": cases, "regression_risks": []}


def test_pattern_matches_words_between_keywords():
    scenario = {"name": "bad code", "keywords": [],
                "patterns": [r"(wrong|incorrect|invalid|expired)\s+(one-time\s+|confirmation\s+)?(code|otp)"]}
    for text in ("Enter wrong one-time code", "Error: Invalid confirmation code", "The code is wrong"):
        out = _output_with(text)
        expected = text != "The code is wrong"
        assert check_scenario(out, scenario).passed is expected, text


def test_pattern_does_not_match_correct_code():
    scenario = {"name": "bad code", "keywords": [],
                "patterns": [r"(wrong|incorrect|invalid|expired)\s+(one-time\s+)?(code|otp)"]}
    assert not check_scenario(_output_with("Enter correct one-time code"), scenario).passed


def test_scenario_must_match_inside_one_test_case():
    """Words spread across different test cases must not count as coverage."""
    from conftest import make_case
    spec = {"name": "lockout with correct password", "keywords": [], "all_of": [r"lock", r"correct password"]}
    split = {"feature": "x", "regression_risks": [], "test_cases": [
        make_case(1, "negative", "Account lock after failures", ["a", "b"], "The account gets locked"),
        make_case(2, "positive", "Login", ["Enter correct password", "Submit"], "User is logged in successfully"),
    ]}
    together = {"feature": "x", "regression_risks": [], "test_cases": [
        make_case(1, "negative", "Locked account login", ["Enter correct password", "Submit"], "The account is still locked"),
    ]}
    assert not check_scenario(split, spec).passed
    assert check_scenario(together, spec).passed


def test_regression_risks_do_not_count_as_a_test():
    from conftest import make_case
    spec = {"name": "x", "keywords": ["captcha"]}
    out = {"feature": "x", "regression_risks": ["captcha might break"],
           "test_cases": [make_case(1, "positive", "Login", ["a", "b"], "User is logged in fine")]}
    assert not check_scenario(out, spec).passed


def test_model_wording_from_real_run_matches_patterns(dataset):
    """Wording the model actually produced in a real run (see README) must count as covered."""
    from conftest import make_case

    def covered(case_id, scenario_name, title, step="Do the thing", expected="The system responds as specified"):
        spec = next(c for c in dataset if c["id"] == case_id)
        scenario = next(s for s in spec["required_scenarios"] if s["name"] == scenario_name)
        out = {"feature": "x", "regression_risks": [],
               "test_cases": [make_case(1, "edge_case", title, [step, "Submit"], expected)]}
        return check_scenario(out, scenario).passed

    assert covered("file_upload", "size boundary", "Upload file exactly at 5 MB limit")
    assert covered("wishlist_reservation", "optional link and price", "Add item with empty optional fields")
    assert covered("shopping_cart", "quantity above maximum", "Add product with quantity exceeding maximum")
    assert not covered("file_upload", "multiple files", "Upload when no file selected")


def test_locked_account_with_correct_password_scenario(dataset):
    """Real model wording (TC-011) counts; logging in after the lockout expires does not."""
    from conftest import make_case
    spec = next(c for c in dataset if c["id"] == "login_lockout")
    scenario = next(s for s in spec["required_scenarios"] if s["name"] == "correct password while locked")

    def out(title, steps, expected):
        return {"feature": "x", "regression_risks": [],
                "test_cases": [make_case(1, "negative", title, steps, expected)]}

    entered_correct = out("Account lock after repeated failures",
                          ["Enter wrong password 5 times", "Enter correct password", "Click 'Login'"],
                          "Message 'Account temporarily locked' is displayed; login is denied")
    assert check_scenario(entered_correct, scenario).passed   # real model wording, run 0
    covered = out("Attempt login during lockout period",
                  ["Enter email", "Enter password 'Password123!'", "Click 'Login'"],
                  "Message 'Account temporarily locked' is displayed regardless of correct password")
    not_covered = out("Login after lockout period expires",
                      ["Wait 15 minutes", "Enter the correct password", "Click 'Login'"],
                      "Login succeeds and failed attempt counter resets")
    assert check_scenario(covered, scenario).passed
    assert not check_scenario(not_covered, scenario).passed


def test_short_but_specific_expected_result_is_not_flagged(good_output):
    good_output["test_cases"][0]["expected_result"] = "Login succeeds"
    assert check_quality(good_output).passed


def test_one_word_vague_expected_result_is_flagged(good_output):
    for vague in ("Works", "OK.", "Success"):
        good_output["test_cases"][0]["expected_result"] = vague
        assert not check_quality(good_output).passed, vague


def test_weak_password_title_counts_for_registration(dataset):
    from conftest import make_case
    spec = next(c for c in dataset if c["id"] == "registration")
    scenario = next(s for s in spec["required_scenarios"] if s["name"] == "weak password")
    out = {"feature": "x", "regression_risks": [], "test_cases": [
        make_case(1, "negative", "Registration fails with weak password", ["a", "b"], "An error message is shown")]}
    assert check_scenario(out, scenario).passed
