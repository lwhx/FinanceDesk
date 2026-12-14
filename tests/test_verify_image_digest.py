import subprocess

import pytest

from scripts.verify_image_digest import parse_digest, verify_digest

EXPECTED = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
TARGET = "ghcr.io/lwhx/financedesk:latest"


def manifest(digest=EXPECTED):
    return ("Name: ghcr.io/lwhx/financedesk:latest\n"
            "MediaType: application/vnd.oci.image.index.v1+json\n"
            f"Digest: {digest}\n\nManifests:\n"
            f"  Name: ghcr.io/lwhx/financedesk@{OTHER}\n"
            f"  Digest: {OTHER}\n  Platform: linux/amd64\n")


def completed(output="", code=0):
    return subprocess.CompletedProcess(["docker"], code, stdout=output, stderr="")


def test_parse_top_level_not_child_digest():
    assert parse_digest(manifest()) == EXPECTED
    assert parse_digest(manifest().replace("\n", "\r\n")) == EXPECTED
    with pytest.raises(ValueError):
        parse_digest(f"  Digest: {OTHER}\n")
    with pytest.raises(ValueError):
        parse_digest(manifest() + f"Digest: {OTHER}\n")


def test_read_all_inspect_output_without_broken_pipe():
    def run(args, **kwargs):
        assert args == ["docker", "buildx", "imagetools", "inspect", TARGET]
        assert kwargs["capture_output"] and kwargs["text"]
        # Exercise a real producer with output exceeding the pipe buffer.
        # It exits 255 if the consumer abandons the stream after the first digest.
        import sys
        producer = ("import sys\ntry:\n"
                    " sys.stdout.write(" + repr(manifest()) + " + '  detail\\n' * 20000)\n"
                    " sys.stdout.flush()\n"
                    "except BrokenPipeError:\n"
                    " sys.exit(255)\n")
        return subprocess.run([sys.executable, "-c", producer], **kwargs)
    assert verify_digest(TARGET, EXPECTED, run=run) == EXPECTED


def test_retry_transient_inspect_failure_and_registry_mismatch():
    replies = iter([completed(code=255), completed(manifest(OTHER)), completed(manifest())])
    delays = []
    assert verify_digest(TARGET, EXPECTED, run=lambda *a, **k: next(replies),
                         sleep=delays.append) == EXPECTED
    assert delays == [3, 3]


@pytest.mark.parametrize("reply", [completed(code=255), completed(manifest(OTHER)),
                                  completed("no root digest")])
def test_fail_closed_if_registry_cannot_be_verified(reply):
    delays = []
    with pytest.raises(RuntimeError, match="Could not verify"):
        verify_digest(TARGET, EXPECTED, attempts=3, run=lambda *a, **k: reply,
                      sleep=delays.append)
    assert delays == [3, 3]


def test_invalid_expected_digest_rejected_before_inspection():
    with pytest.raises(ValueError):
        verify_digest(TARGET, "not-a-digest", run=lambda *a, **k: pytest.fail("unexpected call"))
