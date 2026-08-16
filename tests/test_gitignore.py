import subprocess
from pathlib import Path


def test_gitignore_covers_review_and_pytest_runtime_dirs():
    repo_root = Path(__file__).resolve().parents[1]
    paths = [
        ".review_tmp/probe.txt",
        ".pytest-final-verify/probe.txt",
        ".pytest-tmp-task3-final-all/probe.txt",
        "pytest-cache-files-example/probe.txt",
        "pytest-temp-local-review/probe.txt",
    ]

    result = subprocess.run(
        ["git", "check-ignore", *paths],
        cwd=repo_root,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == paths
