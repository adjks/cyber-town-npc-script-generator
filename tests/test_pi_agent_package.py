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
    package = package_lock["packages"][f"node_modules/{PI_PACKAGE_NAME}"]

    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version)
    assert package_lock["packages"][""]["dependencies"][PI_PACKAGE_NAME] == version
    assert package["version"] == version
    assert package["bin"] == {"pi": "dist/cli.js"}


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


def test_env_example_describes_settings_parseable_local_pi_contract():
    env_example = (ROOT_DIR / "backend" / ".env.example").read_text(encoding="utf-8")

    assert "PI_ENABLED=true" in env_example
    assert "PI_AGENT_DIR=pi_agent" in env_example
    assert "PI_BASE_URL=http://127.0.0.1:11434/v1" in env_example
    assert "PI_COMMAND=pi" not in env_example
    assert "PI_AGENT_DIR=backend/pi_agent" not in env_example
    assert "Do not commit real provider keys or local credentials" in env_example


def test_readme_describes_local_pi_runtime_commands_and_failure_mode():
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")

    assert "Node.js 22.19.0 或更新版本" in readme
    assert "npm ci --ignore-scripts" in readme
    assert "Copy-Item models.json.example models.json" in readme
    assert "PI_AGENT_DIR=pi_agent" in readme
    assert "node_modules/.bin/pi.cmd" in readme
    assert "stdin/stdout JSON-RPC" in readme
    assert "--no-tools --no-extensions --no-skills" in readme
    assert "不是沙箱" in readme
    assert "HTTP 503" in readme
    assert "Pi runtime unavailable" in readme
    assert "PI_AGENT_DIR=backend/pi_agent" not in readme
    assert "PI_COMMAND=pi" not in readme
    assert "npm install --ignore-scripts" not in readme
    assert "langchain runtime" not in readme.lower()


def test_pi_agent_readme_describes_locked_local_bin_and_disabled_resources():
    pi_readme = (PI_AGENT_DIR / "README.md").read_text(encoding="utf-8")

    assert "Node.js 22.19.0 or newer" in pi_readme
    assert "npm ci --ignore-scripts" in pi_readme
    assert "Copy `models.json.example` to `models.json`" in pi_readme
    assert "`PI_AGENT_DIR=pi_agent`" in pi_readme
    assert "node_modules/.bin/pi.cmd" in pi_readme
    assert "does not fall back to a globally installed bare `pi` command" in pi_readme
    assert "does not ship with a remote default model" in pi_readme
    assert "stdin/stdout JSON-RPC" in pi_readme
    assert "--no-tools --no-extensions --no-skills" in pi_readme
    assert "not a sandbox" in pi_readme
    assert "Do not commit local API keys" in pi_readme
    assert "HTTP 503" in pi_readme
    assert "npm install --ignore-scripts" not in pi_readme
    assert "PI_COMMAND=pi" not in pi_readme
    assert "PI_AGENT_DIR=backend/pi_agent" not in pi_readme


def test_design_doc_matches_runtime_security_contract():
    design = (
        ROOT_DIR
        / "docs"
        / "superpowers"
        / "specs"
        / "2026-08-16-pi-agent-runtime-design.md"
    ).read_text(encoding="utf-8")

    assert "PI_AGENT_DIR 示例值为 pi_agent" in design
    assert "node_modules/.bin/pi.cmd" in design
    assert "--no-tools、--no-extensions、--no-skills" in design
    assert "不回退到全局裸 pi" in design
    assert "不是沙箱" in design
    assert "503" in design
    assert "PI_AGENT_DIR=backend/pi_agent" not in design
    assert "langchain runtime" not in design.lower()
