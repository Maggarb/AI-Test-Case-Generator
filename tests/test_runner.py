import json

import pytest

import run_evals
from run_evals import call_with_retry, compare, evaluate, load_dataset, main


def test_dataset_is_well_formed(dataset):
    ids = [c["id"] for c in dataset]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    for case in dataset:
        assert case["requirement"].strip()
        assert case["required_scenarios"], f"{case['id']} has no scenarios"
        for s in case["required_scenarios"]:
            assert s["name"] and s["keywords"]
            assert all(k == k.lower() for k in s["keywords"]), "keywords must be lowercase"


def test_perfect_generator_gets_full_score(good_output, password_spec):
    results = evaluate([password_spec], lambda _req: good_output, runs=3)
    case = results["cases"]["password_reset"]
    assert case["pass_rate"] == 1.0
    assert case["mean_score"] == 1.0
    assert case["stdev"] == 0.0


def test_generator_crash_counts_as_failed_run(password_spec):
    def broken(_req):
        raise ValueError("Model did not return valid JSON")

    results = evaluate([password_spec], broken, runs=2)
    case = results["cases"]["password_reset"]
    assert case["pass_rate"] == 0.0
    assert case["runs"][0]["checks"][0]["name"] == "generated_valid_output"


def test_noise_is_measured(good_output, password_spec):
    """A generator that is sometimes good and sometimes bad must show stdev > 0."""
    outputs = iter([good_output, {"feature": "broken"}, good_output, {"feature": "broken"}])
    results = evaluate([password_spec], lambda _req: next(outputs), runs=4)
    case = results["cases"]["password_reset"]
    assert case["pass_rate"] == 0.5
    assert case["stdev"] > 0


def test_retry_on_rate_limit_then_success():
    calls = {"n": 0}
    waits = []

    def flaky(_req):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("API error 429: rate limit")
        return {"ok": True}

    assert call_with_retry(flaky, "req", sleep=waits.append) == {"ok": True}
    assert calls["n"] == 3 and len(waits) == 2


def test_no_retry_on_other_errors():
    def bad(_req):
        raise RuntimeError("API error 401: unauthorized")

    with pytest.raises(RuntimeError):
        call_with_retry(bad, "req", sleep=lambda s: None)


def _results(score_by_case):
    cases = {k: {"mean_score": v, "pass_rate": v} for k, v in score_by_case.items()}
    mean = sum(score_by_case.values()) / len(score_by_case)
    return {"cases": cases, "summary": {"mean_score": mean, "pass_rate": mean}}


def test_compare_flags_regression():
    baseline = _results({"a": 0.9, "b": 0.9})
    current = _results({"a": 0.9, "b": 0.6})
    cmp = compare(current, baseline, max_drop=0.1)
    assert cmp["regressions"] == ["b"]
    assert cmp["overall_delta"] < 0


def test_compare_ignores_small_drops_and_improvements():
    baseline = _results({"a": 0.9, "b": 0.5})
    current = _results({"a": 0.85, "b": 0.8})
    assert compare(current, baseline, max_drop=0.1)["regressions"] == []


def test_cli_mock_run_saves_results(tmp_path, capsys):
    out = tmp_path / "r.json"
    code = main(["--mock", "--runs", "2", "--out", str(out)])
    assert code == 0
    data = json.loads(out.read_text())
    assert data["meta"]["cases"] == len(load_dataset(run_evals.DEFAULT_DATASET))


def test_cli_fail_under_sets_exit_code(tmp_path):
    out = tmp_path / "r.json"
    assert main(["--mock", "--runs", "1", "--out", str(out), "--fail-under", "0.99"]) == 1


def test_cli_baseline_regression_exits_nonzero(tmp_path):
    baseline = tmp_path / "base.json"
    main(["--mock", "--runs", "1", "--out", str(baseline)])
    data = json.loads(baseline.read_text())
    for case in data["cases"].values():
        case["mean_score"] = 1.0  # pretend the baseline was perfect
    data["summary"]["mean_score"] = 1.0
    baseline.write_text(json.dumps(data))
    code = main(["--mock", "--runs", "1", "--out", str(tmp_path / "now.json"),
                 "--baseline", str(baseline), "--max-drop", "0.1"])
    assert code == 1


def test_report_warns_when_runs_crashed(password_spec, capsys):
    """Invalid JSON is a model failure: it counts as 0 and is flagged."""
    def broken(_req):
        raise ValueError("Model did not return valid JSON.\nError: bad")

    results = evaluate([password_spec], broken, runs=2)
    assert results["summary"]["crashed_runs"] == 2
    assert results["cases"]["password_reset"]["mean_score"] == 0.0
    run_evals.print_report(results)
    out = capsys.readouterr().out
    assert "2 of 2 runs returned unusable output" in out


def test_api_errors_are_skipped_not_scored(good_output, password_spec, capsys):
    """A rate-limit or bad-key error says nothing about the model, so it is excluded from the score."""
    answers = iter([RuntimeError("API error 404: model_not_found"), good_output])

    def flaky(_req):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    results = evaluate([password_spec], flaky, runs=2)
    case = results["cases"]["password_reset"]
    assert case["scored_runs"] == 1 and case["skipped_runs"] == 1
    assert case["mean_score"] == 1.0          # not dragged down by the skipped run
    assert results["summary"]["skipped_runs"] == 1
    run_evals.print_report(results)
    out = capsys.readouterr().out
    assert "1 of 2 runs were skipped" in out and "model_not_found" in out


def test_all_runs_skipped_gives_zero_with_warning(password_spec):
    def down(_req):
        raise RuntimeError("API error 401: unauthorized")

    results = evaluate([password_spec], down, runs=2)
    assert results["cases"]["password_reset"]["scored_runs"] == 0
    assert results["summary"]["mean_score"] == 0.0
    assert results["summary"]["skipped_runs"] == 2


def test_retry_after_is_parsed_and_used():
    assert run_evals.retry_after_seconds("Please try again in 3.5s.") == 4.5
    assert run_evals.retry_after_seconds("Please try again in 1m7.2s.") == 68.2
    assert run_evals.retry_after_seconds("no hint here") is None

    waits, calls = [], {"n": 0}

    def limited(_req):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("API error 429: Please try again in 30s.")
        return {"ok": True}

    assert call_with_retry(limited, "r", sleep=waits.append) == {"ok": True}
    assert waits == [31.0]


def test_daily_limit_fails_fast_instead_of_waiting_for_minutes():
    waits = []

    def daily(_req):
        raise RuntimeError("API error 429: tokens per day. Please try again in 14m30s.")

    with pytest.raises(RuntimeError):
        call_with_retry(daily, "r", sleep=waits.append)
    assert waits == []


def test_progress_callback_called_for_every_run(good_output, password_spec):
    seen = []
    evaluate([password_spec], lambda _r: good_output, runs=3,
             on_progress=lambda cid, i, n, res, so_far: seen.append((cid, i, n)))
    assert seen == [("password_reset", 0, 3), ("password_reset", 1, 3), ("password_reset", 2, 3)]


def test_cli_prints_progress_and_removes_partial_file(tmp_path, capsys):
    out = tmp_path / "r.json"
    main(["--mock", "--runs", "1", "--only", "search", "--out", str(out)])
    text = capsys.readouterr().out
    assert "[1/1] search run 1/1" in text
    assert out.exists() and not (tmp_path / "r.partial.json").exists()


def test_inspect_failures_lists_every_run(tmp_path, capsys):
    import inspect_run
    out = tmp_path / "r.json"
    main(["--mock", "--runs", "2", "--only", "search", "--out", str(out)])
    inspect_run.main([str(out), "search", "--failures"])
    text = capsys.readouterr().out
    assert "search run 0" in text and "search run 1" in text and "scenario:" in text


def test_no_crash_warning_for_normal_runs(good_output, password_spec, capsys):
    results = evaluate([password_spec], lambda _req: good_output, runs=2)
    assert results["summary"]["crashed_runs"] == 0
    run_evals.print_report(results)
    assert "crashed" not in capsys.readouterr().out


def test_outputs_are_saved_for_inspection(good_output, password_spec):
    results = evaluate([password_spec], lambda _req: good_output, runs=1)
    assert results["cases"]["password_reset"]["runs"][0]["output"] == good_output


def test_only_runs_selected_cases(tmp_path):
    out = tmp_path / "r.json"
    main(["--mock", "--runs", "1", "--only", "search,file_upload", "--out", str(out)])
    assert set(json.loads(out.read_text())["cases"]) == {"search", "file_upload"}


def test_only_rejects_unknown_case(tmp_path):
    with pytest.raises(SystemExit):
        main(["--mock", "--only", "nope", "--out", str(tmp_path / "r.json")])


def test_inspect_run_prints_failed_checks(tmp_path, capsys):
    import inspect_run
    out = tmp_path / "r.json"
    main(["--mock", "--runs", "1", "--only", "search", "--out", str(out)])
    inspect_run.main([str(out), "search", "--full"])
    text = capsys.readouterr().out
    assert "Failed checks" in text and "scenario:" in text and "Happy path" in text


def test_dataset_patterns_are_valid_regex(dataset):
    import re
    for case in dataset:
        for s in case["required_scenarios"]:
            for pattern in s.get("patterns", []):
                re.compile(pattern)


def test_debug_crash_extracts_context_around_error():
    import debug_crash
    raw = "x" * 300 + 'BAD "quote" HERE' + "y" * 300
    msg = f"Model did not return valid JSON.\nError: Expecting ',' delimiter: line 1 column 301 (char 300)\nRaw:\n{raw}"
    pos, text = debug_crash.error_context(msg)
    assert pos == 300 and 'BAD "quote" HERE' in text


def test_debug_crash_returns_none_for_other_errors():
    import debug_crash
    assert debug_crash.error_context("something else") is None


def test_crashed_run_keeps_full_error_and_inspect_shows_context(password_spec, tmp_path, capsys):
    import inspect_run

    raw = "a" * 400 + 'BROKEN "quote"' + "b" * 400
    full = f"Model did not return valid JSON.\nError: Expecting ',' delimiter (char 400)\nRaw:\n{raw}"

    def broken(_req):
        raise ValueError(full)

    results = evaluate([password_spec], broken, runs=1)
    run = results["cases"]["password_reset"]["runs"][0]
    assert run["error_full"] == full
    assert len(run["checks"][0]["detail"]) < len(full)

    path = tmp_path / "r.json"
    path.write_text(json.dumps(results))
    inspect_run.main([str(path), "password_reset"])
    assert 'BROKEN "quote"' in capsys.readouterr().out


def test_rescore_reflects_changed_keywords(good_output, password_spec):
    import copy
    import rescore
    results = evaluate([password_spec], lambda _req: good_output, runs=2)
    stricter = copy.deepcopy(password_spec)
    stricter["required_scenarios"].append({"name": "captcha", "keywords": ["captcha"]})
    new = rescore.rescore(results, [stricter])
    assert results["cases"]["password_reset"]["mean_score"] == 1.0
    assert new["cases"]["password_reset"]["mean_score"] < 1.0
    assert new["summary"]["mean_score"] == new["cases"]["password_reset"]["mean_score"]


def test_inspect_run_survives_a_legacy_console_encoding(tmp_path):
    """Regression test: a non-breaking hyphen in a title crashed printing under cp1252 on Windows."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    run = {"score": 0.9, "passed": False,
           "checks": [{"name": "scenario: x", "passed": False, "detail": "no matching test case"}],
           "output": {"feature": "f", "regression_risks": [], "test_cases": [
               {"id": "TC-001", "category": "negative", "title": "Login with non\u2011existent email",
                "preconditions": "p", "steps": ["a", "b"], "expected_result": "An error is shown", "priority": "low"}]}}
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"meta": {}, "summary": {}, "cases": {"login": {"runs": [run]}}}), encoding="utf-8")

    script = Path(run_evals.__file__).parent / "inspect_run.py"
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    proc = subprocess.run([sys.executable, str(script), str(path), "login", "--full"],
                          capture_output=True, env=env)
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")
    assert b"TC-001" in proc.stdout


def test_rescore_recognises_api_errors_saved_by_older_versions(good_output, password_spec):
    import rescore
    results = evaluate([password_spec], lambda _r: good_output, runs=2)
    crashed = results["cases"]["password_reset"]["runs"][1]
    crashed.clear()
    crashed.update({"score": 0.0, "passed": False,   # shape saved before infra_error existed
                    "checks": [{"name": "generated_valid_output", "passed": False,
                                "detail": "RuntimeError: API error 429: Rate limit reached"}]})
    new = rescore.rescore(results, [password_spec])
    case = new["cases"]["password_reset"]
    assert case["scored_runs"] == 1 and case["skipped_runs"] == 1
    assert case["mean_score"] == 1.0


def test_run_where_nothing_was_scored_fails_ci(password_spec):
    """A missing key or dead API must not produce a green check that measured nothing."""
    def down(_req):
        raise RuntimeError("API error 401: unauthorized")

    results = evaluate([password_spec], down, runs=2)
    messages = run_evals.failure_messages(results)
    assert any("no runs could be scored" in m for m in messages)


def test_healthy_run_has_no_failure_messages(good_output, password_spec):
    results = evaluate([password_spec], lambda _r: good_output, runs=2)
    assert run_evals.failure_messages(results) == []


def test_partly_skipped_run_still_passes(good_output, password_spec):
    answers = iter([RuntimeError("API error 429: tokens per day"), good_output])

    def flaky(_req):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    results = evaluate([password_spec], flaky, runs=2, sleep=lambda _s: None)
    assert run_evals.failure_messages(results) == []   # one run was scored and fine
