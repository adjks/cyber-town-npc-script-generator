from __future__ import annotations

import json
import re
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
PI_AGENT_DIR = ROOT_DIR / "backend" / "pi_agent"
PI_PACKAGE_NAME = "@earendil-works/pi-coding-agent"


def test_pi_agent_dependency_uses_exact_version_and_lockfile():
    package_json = json.loads((PI_AGENT_DIR / "package.json").read_text())
    package_lock = json.loads((PI_AGENT_DIR / "package-lock.json").read_text())

    version = package_json["dependencies"][PI_PACKAGE_NAME]

    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version)
    assert package_lock["packages"][""]["dependencies"][PI_PACKAGE_NAME] == version
    assert (
        package_lock["packages"][f"node_modules/{PI_PACKAGE_NAME}"]["version"]
        == version
    )


def test_registry_lockfile_packages_include_integrity():
    package_lock = json.loads((PI_AGENT_DIR / "package-lock.json").read_text())
    missing_integrity = []

    for path, package in package_lock["packages"].items():
        resolved = package.get("resolved", "")
        is_registry_package = resolved.startswith("http://") or resolved.startswith(
            "https://"
        )
        is_local_package = package.get("link") or resolved.startswith("file:")
        if is_registry_package and not is_local_package and not package.get("integrity"):
            missing_integrity.append(path)

    assert missing_integrity == []


def test_langchain_runtime_dependencies_are_removed_after_task_three():
    requirements = (ROOT_DIR / "backend" / "requirements.txt").read_text().splitlines()

    assert "langchain" not in requirements
    assert "langchain-openai" not in requirements


def test_agent_runtime_has_no_langchain_imports_after_task_three():
    source = (ROOT_DIR / "backend" / "agents.py").read_text()

    assert "langchain" not in source.lower()
    assert "ChatOpenAI" not in source
