# AI Test Case Generator

Generate structured manual test cases from software requirements using **Groq AI**.

This tool takes a feature requirement (text or file), sends it to the Groq API, and generates comprehensive manual test cases covering:

* ✅ Positive (happy path) scenarios
* ✅ Negative scenarios
* ✅ Edge cases
* ✅ Regression risks

The generated test cases can be displayed in the terminal or exported to CSV for use with tools such as Jira, TestRail, or Xray.

---

## Features

```
Requirement (text) → Groq API → Structured JSON → Console output + CSV export
```

* Uses the **Groq API** (OpenAI-compatible API)
* No third-party Python dependencies required
* Accepts requirements from the command line or a text file
* Outputs structured JSON
* Exports test cases to CSV

---

## Requirements

* Python 3.10+
* A free Groq API key

Create a free account and generate an API key at:

https://console.groq.com

---

## Installation

Clone the repository:

```bash
git clone https://github.com/Maggarb/AI-Test-Case-Generator.git
cd AI-Test-Case-Generator
```

No additional packages are required.

---

## Configure the API Key

### Windows PowerShell

```powershell
$env:GROQ_API_KEY="your-api-key"
```

### Windows Command Prompt

```cmd
set GROQ_API_KEY=your-api-key
```

### Linux / macOS

```bash
export GROQ_API_KEY="your-api-key"
```

---

## Usage

Generate test cases from a text file:

```bash
python src/generator.py --file examples/sample_requirement.txt
```

Generate test cases directly from the command line:

```bash
python src/generator.py "Users should be able to reset their password using email."
```

Export the results to CSV:

```bash
python src/generator.py --file examples/sample_requirement.txt --csv output.csv
```

---

## Example Output

```text
======================================================================
FEATURE: Password Reset
======================================================================

[TC-001] Reset password with valid email
Priority: High

Preconditions:
- User has a registered account

Steps:
1. Open the login page.
2. Click "Forgot Password".
3. Enter a registered email.
4. Submit the request.

Expected Result:
Password reset instructions are sent to the user's email.

Regression Risks:
- Email delivery
- Login functionality
```

---

## Project Structure

```
AI-Test-Case-Generator/
├── src/generator.py          # the generator (CLI + Groq API call)
├── examples/sample_requirement.txt
├── evals/
│   ├── dataset.json          # 8 requirements + scenarios a good answer must cover
│   ├── scorers.py            # deterministic, rule-based checks
│   ├── run_evals.py          # runner, noise measurement, baseline comparison
│   └── results/              # saved runs (git-ignored)
├── tests/                    # pytest tests for the scorers, runner and generator
└── .github/workflows/
    ├── tests.yml             # unit tests on every push (no API key needed)
    └── evals.yml             # real-model evals, manual or weekly
```

---

## Evaluating the generator

Generating test cases is only useful if the output is complete and trustworthy, so this repo includes an
eval harness that measures it and catches regressions when the prompt or model changes.

**How it works**

1. `evals/dataset.json` holds 8 feature requirements (password reset, login lockout, cart, registration,
   search, file upload, money transfer, wishlist reservations). Each lists the scenarios a good answer
   must cover, for example "expired reset link" or "owner cannot see reservations".
2. `evals/run_evals.py` sends each requirement to the generator several times (default 3), because LLM
   output varies between runs.
3. `evals/scorers.py` scores every output with deterministic checks:
   - **Schema:** valid structure, allowed categories and priorities, no blank steps
   - **Coverage:** positive, negative and edge-case categories all present; minimum number of cases
   - **Required scenarios:** each scenario from the dataset is mentioned somewhere in the test cases
   - **Quality:** no duplicate ids or titles, no vague expected results ("works as expected"), at least 2 steps
4. The report shows pass rate, mean score and standard deviation per case, the most common failures,
   and the change against a saved baseline.

```
python evals/run_evals.py --runs 3                                  # run against the real model
python evals/run_evals.py --runs 3 --baseline evals/baseline.json   # also compare with a baseline
python evals/run_evals.py --mock                                    # pipeline check, no API key
python -m pytest                                                    # unit tests
```

A run exits with code 1 if any case drops by more than `--max-drop` (default 0.10) against the baseline,
or if the overall score is under `--fail-under`. To set a baseline, copy a result file you trust to
`evals/baseline.json` and commit it.

**Design choices and limits**

- **No LLM judge.** Every score comes from plain code, so results are repeatable and easy to explain.
  A model-graded check would be a sensible addition for questions rules cannot answer, such as whether
  a test step is actually clear, but it would need its own validation against human judgement.
- **Keyword matching is an approximation.** A scenario counts as covered if one test case contains one of
  its keywords or regex patterns (or, with `all_of`, several things together). This can miss a correct test that uses different wording (false failure) and can
  accept a test that mentions a keyword in passing (false pass). The scorer unit tests lock in the
  intended behaviour, and the keyword lists are meant to be tuned as results are reviewed.
- **Small dataset.** 8 requirements is enough to catch large changes, not small ones. Scores should be
  read as a trend, not a precise measure.
- **Results from the real model** are not committed here until a run has been reviewed by hand.

## AI Model

The model is set by the `GROQ_MODEL` environment variable and defaults to `openai/gpt-oss-20b`.
Groq retires and adds models regularly, so list what your key can use and pick one:

```
python src/generator.py --list-models
$env:GROQ_MODEL="model-id"        # PowerShell;  export GROQ_MODEL=model-id on Linux/macOS
```

Eval result files record which model produced them, so runs with different models can be compared.

Related settings: `GROQ_MAX_TOKENS` (default 6000) and `GROQ_REASONING_EFFORT` (default `low` for
`gpt-oss` models, `off` to omit it). Reasoning models spend part of the token budget on thinking, so a
budget that is too small cuts the JSON off and the run is reported as crashed.

**Free-tier tip:** token-per-minute limits are tight, so the runner pauses 25 seconds between calls by
default. Use `--only search,file_upload` to re-run a few cases, and inspect results with:

```
python evals/inspect_run.py evals/results/<file>.json search --full
```

**Retries:** if the model returns invalid JSON, the generator tries again (`GROQ_ATTEMPTS`, default 3).
During development one requirement (account registration) produced invalid JSON in 3 of 4 attempts with
`openai/gpt-oss-20b`, so a single retry reduces the problem but does not remove it. The eval measures the
generator as a user would experience it, with retries included, and a run only counts as crashed if every
attempt fails. Failed runs keep the model's raw text in the results file so the cause can be inspected.

**Re-scoring without the API:** result files keep the model's output, so after changing keywords you can
re-score an earlier run for free and compare:

```
python evals/rescore.py evals/results/<file>.json
```

Only change a scenario's keywords when the model's output genuinely covered the scenario. A real miss (for
example no test for uploading several files at once) is a finding about the model, not a scorer bug.

**API errors are not model failures.** A rate limit, bad key or unknown model says nothing about quality, so
those runs are marked as skipped and left out of the scores (the report shows `scored 2/3`). Invalid JSON from
the model is different: it counts as a score of 0. On a rate limit the runner waits for the time the API asks
for (up to 2 minutes; a longer wait means a daily limit, so it stops instead of waiting).

**Progress:** the runner prints one line per run and keeps `<results>.partial.json` while it works, so an
interrupted run is not lost completely.

**Scoring decisions made while reviewing real model output**

- *Short expected results are fine, vague ones are not.* "Login succeeds" passes the quality check; "works" or
  "works as expected" does not.
- *A locked account with the correct password* counts as covered when one test case locks the account, enters
  the correct password, and expects a locked or denied outcome. Logging in after the lockout expires does not.
- *One test for two rules does not count as two.* A single test that enters a password breaking both the
  length rule and the number rule hides which rule failed, so the "too short" and "without number" scenarios
  stay unmet. This is a judgement call: a stricter reading of "test one rule at a time".
- *A missing test is a finding, not a scorer bug.* For example, the model often omits "log in before the email
  is verified" and "upload several files at once".
