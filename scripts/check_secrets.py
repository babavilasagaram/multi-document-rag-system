"""Fail on unreviewed detect-secrets findings without printing their values."""
import json
from pathlib import Path
import re
import subprocess
import sys


def reviewed(path, line):
    if path == "pnpm-lock.yaml":
        return re.fullmatch(r"\s*resolution: \{integrity: sha512-[A-Za-z0-9/+]{86}==\}", line)
    if path in (".env.example", "README.md"):
        return re.fullmatch(r"DATABASE_URL=postgresql://" r"username:password@localhost:5432/(rag_db|database_name)", line)
    if path == "requirements-safety.txt":
        return line == "detect-secrets==1.5.0"  # pragma: allowlist secret
    if path == "app/embeddings/onnx_backend.py":
        return re.fullmatch(r'REVISION = "[0-9a-f]{40}"', line)
    if path == "tests/test_backend.py":
        return line == 'secret = "PRIVATE-SENTINEL"'  # pragma: allowlist secret
    if path == ".github/workflows/safety.yml":
        return re.fullmatch(r"\s*(?:POSTGRES_PASSWORD: ci-only|GROQ_API_KEY: offline-test|"
                            r"(?:DATABASE_URL|VERSION_TEST_DSN): postgresql://"
                            r"postgres:ci-only@127\.0\.0\.1:5432/rag_versions_test)", line)
    return False


def main():
    report = subprocess.check_output([sys.executable, "-m", "detect_secrets", "scan", "--no-verify"])
    failed = False
    for filename, findings in json.loads(report)["results"].items():
        path = Path(filename)
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        for finding in findings:
            number = finding["line_number"]
            if not reviewed(path.as_posix(), lines[number - 1]):
                print(f"{path}:{number} review {finding['type']}")
                failed = True
    if failed:
        sys.exit(1)
    print("No unreviewed findings in tracked files")


if __name__ == "__main__":
    main()
