"""Run regression tests and exercise the app over the Docker network."""
import json
import subprocess
import sys
from urllib.request import urlopen


def main():
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], check=True)
    for path in ("/health", "/api/notices", "/api/meta", "/", "/static/app.js"):
        with urlopen("http://app:8000" + path, timeout=10) as response:
            body = response.read()
        if path == "/health" and json.loads(body)["status"] != "ok":
            raise RuntimeError("app is not ready")
        if path == "/api/notices" and not isinstance(json.loads(body)["items"], list):
            raise RuntimeError("invalid notice response")
        if not body:
            raise RuntimeError(f"empty response at {path}")
        print(f"OK {path}")


if __name__ == "__main__":
    main()
