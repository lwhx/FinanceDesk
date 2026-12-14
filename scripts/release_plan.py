"""Validate the publication target without trusting arbitrary workflow inputs."""
import json
import os
import re
from pathlib import Path

VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


def plan_release(event, ref, requested, backend_version, frontend_version):
    if (backend_version != frontend_version or
            not VERSION.fullmatch(backend_version) or len(backend_version) > 60):
        raise ValueError("Backend and frontend versions must match and be valid X.Y.Z")
    if event == "push" and ref == "refs/heads/main":
        target = "latest"
    elif event == "push" and ref.startswith("refs/tags/"):
        target = ref.removeprefix("refs/tags/")
        if target != "v" + backend_version:
            raise ValueError("Version tag must match both source versions")
    elif event == "workflow_dispatch" and ref == "refs/heads/main":
        target = requested
        if target not in ("latest", "v" + backend_version):
            raise ValueError("Choose latest or the exact source version (vX.Y.Z)")
    else:
        raise ValueError("Publication is restricted to main and exact version tags")
    return {"target_tag": target, "versioned": str(target != "latest").lower(),
            "source_version": backend_version}


def main():
    from backend import __version__

    plan = plan_release(os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REF"],
                        os.environ.get("REQUESTED_VERSION", ""), __version__,
                        json.loads(Path("frontend/package.json").read_text())["version"])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for key, value in plan.items():
            output.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
