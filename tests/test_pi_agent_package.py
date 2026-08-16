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


def test_backend_main_has_no_openai_runtime_dependency_after_task_three():
    requirements = (ROOT_DIR / "backend" / "requirements.txt").read_text().splitlines()
    source = (ROOT_DIR / "backend" / "main.py").read_text()

    assert "openai" not in requirements
    assert "from openai" not in source
    assert "APIConnectionError" not in source
    assert "APIError" not in source


def test_readme_describes_pi_runtime_after_task_three():
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    pi_readme = (PI_AGENT_DIR / "README.md").read_text(encoding="utf-8")

    assert "LangChain" not in readme
    assert "langchain" not in readme
    assert "LangChain runtime dependencies" not in pi_readme
    assert "Pi" in readme


def test_runtime_docs_describe_local_pi_deployment_contract():
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    pi_readme = (PI_AGENT_DIR / "README.md").read_text(encoding="utf-8")
    design = (
        ROOT_DIR
        / "docs"
        / "superpowers"
        / "specs"
        / "2026-08-16-pi-agent-runtime-design.md"
    ).read_text(encoding="utf-8")
    env_example = (ROOT_DIR / "backend" / ".env.example").read_text(encoding="utf-8")
    combined = "\n".join([readme, pi_readme, design, env_example])
    combined_lower = combined.lower()

    required_phrases = [
        "Node.js 22.19.0 or newer",
        "npm ci --ignore-scripts",
        "models.json.example` to `models.json",
        "http://127.0.0.1:11434/v1",
        "loopback",
        "stdin/stdout JSON-RPC",
        "503",
        "Do not commit",
    ]

    for phrase in required_phrases:
        assert phrase in combined

    for phrase in [
        "does not ship with a remote default model",
        "do not enable pi tools or extensions",
    ]:
        assert phrase in combined_lower

    assert "npm install --ignore-scripts" not in combined
    assert "langchain runtime" not in combined.lower()
