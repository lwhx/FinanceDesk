"""Verify a registry tag after promotion without closing Buildx's output pipe early."""
import re
import subprocess
import sys
import time

DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
# The index digest is an unindented field; child manifests are indented.
ROOT_DIGEST = re.compile(r"^Digest:[ \t]+(sha256:[a-f0-9]{64})[ \t]*\r?$", re.MULTILINE)


def parse_digest(output):
    matches = ROOT_DIGEST.findall(output)
    if len(matches) != 1:
        raise ValueError("Expected exactly one top-level image digest")
    return matches[0]


def verify_digest(target, expected, attempts=5, delay=3, run=subprocess.run, sleep=time.sleep):
    if not DIGEST.fullmatch(expected):
        raise ValueError("Invalid expected SHA-256 digest")
    for attempt in range(1, attempts + 1):
        try:
            result = run(["docker", "buildx", "imagetools", "inspect", target],
                         capture_output=True, text=True, timeout=30, check=False)
            if result.returncode != 0:
                problem = f"Buildx inspect exited {result.returncode}"
            else:
                actual = parse_digest(result.stdout)
                if actual == expected:
                    print(f"Verified {target} -> {actual}")
                    return actual
                problem = f"digest mismatch: expected {expected}, received {actual}"
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            problem = str(exc)
        print(f"Registry verification {attempt}/{attempts}: {problem}", file=sys.stderr)
        if attempt < attempts:
            sleep(delay)
    raise RuntimeError(f"Could not verify promoted image {target} against {expected}")


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "--parse":
        print(parse_digest(sys.stdin.read()))
    elif len(sys.argv) == 3:
        verify_digest(sys.argv[1], sys.argv[2])
    else:
        raise SystemExit("Usage: verify_image_digest.py IMAGE EXPECTED_DIGEST | --parse")


if __name__ == "__main__":
    main()
