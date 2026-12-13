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
