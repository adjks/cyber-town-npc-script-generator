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


def test_langchain_runtime_dependencies_remain_until_task_three():
    requirements = (ROOT_DIR / "backend" / "requirements.txt").read_text().splitlines()

    assert "langchain" in requirements
    assert "langchain-openai" in requirements
