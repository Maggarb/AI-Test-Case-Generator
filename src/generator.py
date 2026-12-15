"""
AI Test Case Generator
=======================
Uses Groq API (free) via direct HTTP requests — no external libraries
needed beyond the Python standard library. Works on any Python version.
https://console.groq.com
"""

import os
import sys
import time
import json
import csv
import argparse
import urllib.request
import urllib.error

from validation import find_problem

def get_api_key() -> str:
    """Read the Groq API key at call time (so the module can be imported without one)."""
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise EnvironmentError(
            "GROQ_API_KEY not set.\n"
            "Get a free key at: https://console.groq.com\n"
            "On Windows PowerShell run:\n"
            '  $env:GROQ_API_KEY="your-key-here"'
        )
    return key


API_URL = "https://api.groq.com/openai/v1/chat/completions"
# Groq changes its model lineup from time to time. Override without editing code:
#   $env:GROQ_MODEL="model-id"      (list the ids available to your key with --list-models)
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")
MAX_TOKENS = int(os.environ.get("GROQ_MAX_TOKENS", "6000"))

SYSTEM_PROMPT = """You are a senior QA engineer writing manual test cases for a software feature.

Given a feature requirement, generate a comprehensive set of test cases covering:
1. Positive (happy path) scenarios
2. Negative scenarios (invalid input, error handling)
3. Edge cases (boundary values, unusual but valid inputs)
4. Regression risks — what existing functionality might break

Respond ONLY with valid JSON matching this exact structure, no markdown, no code fences, no other text:

{
  "feature": "short feature name",
  "test_cases": [
    {
      "id": "TC-001",
      "category": "positive|negative|edge_case",
      "title": "short test case title",
      "preconditions": "what must be true before this test runs",
      "steps": ["step 1", "step 2", "step 3"],
      "expected_result": "what should happen",
      "priority": "high|medium|low"
    }
  ],
  "regression_risks": ["risk 1", "risk 2"]
}"""


def list_models() -> list:
    """Return the model ids available to this API key."""
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": f"Bearer {get_api_key()}", "User-Agent": "ai-test-case-generator/1.0"},
    )
    with urllib.request.urlopen(req) as response:
        data = json.loads(response.read().decode("utf-8"))
    return sorted(m["id"] for m in data["data"])


def _generate_once(requirement: str) -> dict:
    """Call Groq API via HTTP once and return structured test case data."""
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Feature requirement:\n\n{requirement}"}
        ],
        "temperature": 0.3,
        "max_tokens": MAX_TOKENS,
    }
    # Reasoning models (e.g. openai/gpt-oss-*) spend part of max_tokens on thinking before they
    # answer, which can cut the JSON off. A low effort leaves room for the answer.
    effort = os.environ.get("GROQ_REASONING_EFFORT", "low" if "gpt-oss" in MODEL else "")
    if effort and effort.lower() != "off":
        body["reasoning_effort"] = effort.lower()
    payload = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(
        API_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {get_api_key()}",
            "User-Agent": "ai-test-case-generator/1.0",
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        raise RuntimeError(f"API error {e.code}: {error_body}")

    # Extract text from Groq's OpenAI-compatible response format
    raw_text = result["choices"][0]["message"]["content"].strip()

    # Strip markdown code fences if model adds them anyway
    if raw_text.startswith("```"):
        raw_text = raw_text.split("```")[1]
        if raw_text.startswith("json"):
            raw_text = raw_text[4:]


    try:
        output = json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Model did not return valid JSON.\nError: {e}\nRaw:\n{raw_text}")

    problem = find_problem(output)
    if problem:
        raise ValueError(f"Model output failed validation: {problem}")
    return output


def generate_test_cases(requirement: str, attempts: int = None, pause: float = None) -> dict:
    """Generate test cases, retrying when the model returns invalid JSON.

    LLMs sometimes produce malformed JSON, or JSON in the wrong shape (e.g. an invented category).
    Both are caught and retried; a second attempt often (not always) fixes it.
    API errors (bad key, rate limit, unknown model) are not retried here.
    The number of attempts comes from GROQ_ATTEMPTS (default 3). A short pause between attempts
    (GROQ_RETRY_PAUSE seconds, default 10) keeps retries from tripping per-minute token limits.
    """
    if attempts is None:
        attempts = int(os.environ.get("GROQ_ATTEMPTS", "3"))
    if pause is None:
        pause = float(os.environ.get("GROQ_RETRY_PAUSE", "10"))
    last_error = None
    for attempt in range(max(1, attempts)):
        try:
            return _generate_once(requirement)
        except ValueError as e:  # invalid JSON from the model
            last_error = e
            if attempt < attempts - 1 and pause:
                time.sleep(pause)
    raise last_error


def print_test_cases(data: dict) -> None:
    """Pretty-print test cases to the terminal."""
    print(f"\n{'='*70}")
    print(f"FEATURE: {data['feature']}")
    print(f"{'='*70}\n")

    for tc in data["test_cases"]:
        print(f"[{tc['id']}] {tc['title']}  ({tc['category']}, priority: {tc['priority']})")
        print(f"  Preconditions : {tc['preconditions']}")
        print(f"  Steps:")
        for i, step in enumerate(tc["steps"], 1):
            print(f"    {i}. {step}")
        print(f"  Expected result: {tc['expected_result']}")
        print()

    if data.get("regression_risks"):
        print("REGRESSION RISKS:")
        for risk in data["regression_risks"]:
            print(f"  - {risk}")
        print()


def export_to_csv(data: dict, filepath: str) -> None:
    """Export test cases to CSV for import into Jira, TestRail, or Xray."""
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "ID", "Category", "Title", "Preconditions",
            "Steps", "Expected Result", "Priority"
        ])
        for tc in data["test_cases"]:
            writer.writerow([
                tc["id"],
                tc["category"],
                tc["title"],
                tc["preconditions"],
                " | ".join(tc["steps"]),
                tc["expected_result"],
                tc["priority"],
            ])
    print(f"Exported {len(data['test_cases'])} test cases to {filepath}")


def main():
    try:  # model text may contain characters Windows' default console encoding cannot print
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(
        description="Generate manual test cases from a feature requirement using Groq AI (free)."
    )
    parser.add_argument("requirement", nargs="?", help="Feature requirement text.")
    parser.add_argument("--file", "-f", help="Path to a text file containing the requirement.")
    parser.add_argument("--csv", "-o", help="Export results to this CSV file path.")
    parser.add_argument("--list-models", action="store_true", help="Print model ids available to your key and exit.")
    args = parser.parse_args()

    if args.list_models:
        for model_id in list_models():
            print(model_id)
        return

    if args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            requirement = f.read()
    elif args.requirement:
        requirement = args.requirement
    else:
        parser.error("Provide a requirement as an argument or via --file.")

    print("Generating test cases...")
    data = generate_test_cases(requirement)
    print_test_cases(data)

    if args.csv:
        export_to_csv(data, args.csv)


if __name__ == "__main__":
    main()
