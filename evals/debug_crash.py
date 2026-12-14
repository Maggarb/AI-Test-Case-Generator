"""Run one dataset case once and, if the model's JSON is invalid, show the text around the error.

    py evals/debug_crash.py registration
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def error_context(message: str, width: int = 200):
    """Return (position, text around it) from a 'Model did not return valid JSON' message."""
    pos = re.search(r"\(char (\d+)\)", message)
    parts = message.split("Raw:\n", 1)
    if not pos or len(parts) != 2:
        return None
    raw, n = parts[1], int(pos.group(1))
    return n, raw[max(0, n - width): n + width // 2]


def main() -> None:
    case_id = sys.argv[1] if len(sys.argv) > 1 else "registration"
    with open(ROOT / "evals" / "dataset.json", encoding="utf-8") as f:
        spec = next(c for c in json.load(f) if c["id"] == case_id)

    from generator import generate_test_cases
    try:
        output = generate_test_cases(spec["requirement"])
    except ValueError as e:
        ctx = error_context(str(e))
        print(f"\nThe model's JSON is invalid. {str(e).splitlines()[1]}")
        if ctx:
            print(f"\nText around character {ctx[0]}:\n{'-' * 60}\n{ctx[1]}\n{'-' * 60}")
        return
    print(f"\nWorked this time: {len(output['test_cases'])} test cases, valid JSON.")


if __name__ == "__main__":
    main()
