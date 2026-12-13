import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))


@pytest.fixture
def dataset():
    with open(ROOT / "evals" / "dataset.json", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def password_spec(dataset):
    return next(c for c in dataset if c["id"] == "password_reset")


def make_case(i, category, title, steps, expected, priority="medium"):
    return {
        "id": f"TC-{i:03d}",
        "category": category,
        "title": title,
        "preconditions": "User has a registered account",
        "steps": steps,
        "expected_result": expected,
        "priority": priority,
    }


@pytest.fixture
def good_output():
    """A thorough answer for the password-reset requirement."""
    c = make_case
    return {
        "feature": "Password Reset",
        "test_cases": [
            c(1, "positive", "Reset password with registered email",
              ["Open the login page", "Click Forgot Password", "Enter a registered email", "Submit"],
              "A password reset link is sent to the registered email address", "high"),
            c(2, "negative", "Request reset for unregistered email",
              ["Open Forgot Password", "Enter an unregistered email", "Submit"],
              "No email is sent and the page does not reveal whether the account exists"),
            c(3, "negative", "Use an expired reset link",
              ["Request a reset link", "Wait until the link has expired", "Open the link"],
              "An error explains that the reset link has expired and offers a new request"),
            c(4, "negative", "New password too short",
              ["Open the reset link", "Enter a password with 7 characters", "Submit"],
              "The form shows an error that the password must have at least 8 characters"),
            c(5, "negative", "New password without number",
              ["Open the reset link", "Enter a password with only letters", "Submit"],
              "The form shows an error that the password must contain a number"),
            c(6, "edge_case", "Password with exactly 8 characters and one number",
              ["Open the reset link", "Enter a valid 8 character password with a number", "Submit"],
              "The password is accepted and the reset completes successfully"),
            c(7, "positive", "Redirect to login after reset",
              ["Complete a valid password reset", "Observe the page shown afterwards"],
              "User is redirected to the login page with a confirmation message", "high"),
            c(8, "positive", "Existing sessions are invalidated",
              ["Log in on two browsers", "Reset the password in one browser", "Reload the other browser"],
              "The other browser session is logged out and asks for a new login", "high"),
        ],
        "regression_risks": ["Login", "Email delivery"],
    }
