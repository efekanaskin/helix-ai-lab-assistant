import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE_URL = os.environ.get("HELIX_BASE_URL", "http://127.0.0.1:5001")
USERNAME = os.environ.get("HELIX_TEST_USER", "natasha@bahcesehir.edu.tr")
TIMEOUT_SECONDS = 5

# =====================================================
# TOKEN STORAGE
# Saved after login, sent with every protected request
# =====================================================

_token = None


class TestFailure(Exception):
    pass


def request_json(method, path, body=None, use_token=True):
    url = f"{BASE_URL}{path}"
    data = None
    headers = {}

    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    # Send token with every request if we have one
    if use_token and _token:
        headers["Authorization"] = f"Bearer {_token}"

    request = Request(url, data=data, headers=headers, method=method)

    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise TestFailure(f"{method} {path} returned non-JSON HTTP error {error.code}") from exc
    except URLError as exc:
        raise TestFailure(
            f"Cannot connect to {BASE_URL}. Start the backend first with: python3 app.py"
        ) from exc


def assert_true(condition, message):
    if not condition:
        raise TestFailure(message)


def run_test(name, func):
    func()
    print(f"PASS: {name}")


# =====================================================
# TESTS
# =====================================================

def test_home():
    status, data = request_json("GET", "/", use_token=False)
    assert_true(status == 200, f"Expected HTTP 200, got {status}")
    assert_true(data.get("success") is True, "Home endpoint did not return success=true")
    assert_true(data.get("service") == "HELIX Backend", "Home endpoint service name is wrong")


def test_login():
    global _token

    status, data = request_json("POST", "/login", body={"username": USERNAME}, use_token=False)
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "Login failed")
    assert_true("token" in data, "Login did not return a token")

    # Save token for all future requests
    _token = data["token"]
    assert_true(_token is not None, "Token is None after login")


def test_experiment():
    if not os.environ.get("GEMINI_API_KEY"):
        print("SKIP: experiment endpoint (GEMINI_API_KEY not set)")
        return

    status, data = request_json("GET", "/experiment?name=PCR%20amplification")
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, f"Experiment endpoint failed: {data}")
    assert_true(data.get("type") == "experiment", "Experiment type is wrong")
    exp = data.get("experiment") or {}
    assert_true(exp.get("total_steps", 0) >= 1, "Experiment should have AI-generated steps")


def test_status():
    status, data = request_json("GET", "/status")
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "Status endpoint failed")
    assert_true(data.get("type") == "status", "Status type is wrong")
    assert_true(data.get("current_user") == USERNAME, "Current user is wrong")


def test_temperature_command():
    status, data = request_json("POST", "/command", {"text": "What is the room temperature?"})
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "Temperature command failed")
    assert_true(data.get("type") == "temperature", "Temperature command type is wrong")
    assert_true(data.get("mode") == "Simulation", "Temperature command is not in simulation mode")
    assert_true(data.get("temperature") == 24, "Temperature value is wrong")
    assert_true(data.get("humidity") == 55, "Humidity value is wrong")


def test_ai_command():
    if not os.environ.get("GEMINI_API_KEY"):
        print("SKIP: AI command (GEMINI_API_KEY not set)")
        return

    status, data = request_json("POST", "/command", {"text": "explain PCR with AI"})
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "AI command failed")
    assert_true(data.get("type") == "ai", "AI command type is wrong")
    assert_true(len(data.get("result", "")) > 0, "AI returned empty response")


def test_timer_command():
    status, data = request_json("POST", "/command", {"text": "set a timer for 1 second"})
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "Timer command failed")
    assert_true(data.get("type") == "timer", "Timer command type is wrong")
    assert_true(data.get("duration_seconds") == 1, "Timer duration is wrong")


def test_microphone_command():
    status, data = request_json("POST", "/command", {"text": "listen microphone"})
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "Microphone command failed")
    assert_true(data.get("type") == "microphone", "Microphone command type is wrong")
    assert_true(data.get("hardware_connected") is False, "Microphone should be simulated")


def test_logout():
    status, data = request_json("GET", "/logout")
    assert_true(status == 200, f"Expected HTTP 200, got {status}: {data}")
    assert_true(data.get("success") is True, "Logout failed")


def test_permission_after_logout():
    status, data = request_json("POST", "/command", {"text": "What is the room temperature?"})
    assert_true(status == 403 or status == 200, f"Unexpected HTTP status {status}: {data}")
    assert_true(data.get("success") is False, "Protected command should fail after logout")
    assert_true(data.get("type") == "permission", "Permission error type is wrong")


# =====================================================
# MAIN
# =====================================================

def main():
    tests = [
        ("home endpoint", test_home),
        ("login endpoint", test_login),
        ("experiment endpoint", test_experiment),
        ("status endpoint", test_status),
        ("command temperature", test_temperature_command),
        ("command AI", test_ai_command),
        ("command timer", test_timer_command),
        ("command microphone", test_microphone_command),
        ("logout endpoint", test_logout),
        ("permission blocked after logout", test_permission_after_logout),
    ]

    print(f"Testing HELIX backend at {BASE_URL}")
    print(f"Using test user: {USERNAME}")

    try:
        for name, func in tests:
            run_test(name, func)
    except TestFailure as exc:
        print(f"FAIL: {exc}")
        sys.exit(1)

    print("\nAll backend simulation tests passed.")


if __name__ == "__main__":
    main()
