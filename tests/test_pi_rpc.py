from __future__ import annotations

import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings
from backend.provider.pi_rpc import PiRpcClient, PiRuntimeError


class FakeStdout:
    def __init__(self, lines: list[str] | None = None, exc: Exception | None = None):
        self._lines = list(lines or [])
        self._exc = exc

    def readline(self) -> str:
        if self._exc is not None:
            raise self._exc
        if not self._lines:
            return ""
        return self._lines.pop(0)


class RecordingStdin(io.StringIO):
    def __init__(self):
        super().__init__()
        self.close_requested = False

    def close(self) -> None:
        self.close_requested = True


class FakeProcess:
    def __init__(
        self,
        stdout_lines: list[str] | None = None,
        stderr: str = "",
        returncode: int | None = None,
        stdout_exc: Exception | None = None,
    ):
        self.stdin = RecordingStdin()
        self.stdout = FakeStdout(stdout_lines, stdout_exc)
        self.stderr = io.StringIO(stderr)
        self.returncode = returncode
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.waited = True
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class FakeFactory:
    def __init__(self, process: FakeProcess):
        self.process = process
        self.calls: list[dict[str, object]] = []

    def __call__(self, command: list[str], **kwargs: object) -> FakeProcess:
        self.calls.append({"command": command, **kwargs})
        return self.process


def rpc_result(request_id: int, result: object) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n"


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    pi_dir = tmp_path / "pi_agent"
    pi_dir.mkdir()
    values = {
        "backend_dir": tmp_path,
        "pi_command": "local-pi",
        "pi_timeout_seconds": 1,
        "pi_model": "test-model",
        "pi_base_url": "http://127.0.0.1:11434/v1",
        "pi_api_key": "super-secret-key",
        "pi_agent_dir": pi_dir,
    }
    values.update(overrides)
    return Settings(**values)


def test_starts_pi_with_strict_rpc_args_cwd_and_secret_env(tmp_path: Path):
    process = FakeProcess([rpc_result(1, {"ok": True}), rpc_result(2, {"final": "hi"})])
    factory = FakeFactory(process)
    settings = make_settings(tmp_path)

    result = PiRpcClient(settings, process_factory=factory).generate("hello")

    assert result == "hi"
    assert factory.calls[0]["command"] == ["local-pi", "--mode", "rpc", "--no-session"]
    assert factory.calls[0]["cwd"] == settings.pi_agent_dir
    env = factory.calls[0]["env"]
    assert env["PI_BASE_URL"] == "http://127.0.0.1:11434/v1"
    assert env["PI_API_KEY"] == "super-secret-key"
    assert env["PI_MODEL"] == "test-model"
    assert "http_proxy" not in {key.lower() for key in env}
    assert process.stdin.close_requested is True
    assert process.terminated is True
    assert process.waited is True


def test_initializes_then_sends_prompt_and_parses_assistant_final(tmp_path: Path):
    process = FakeProcess(
        [
            rpc_result(1, {"session": "ready"}),
            rpc_result(2, {"messages": [{"role": "assistant", "final": "final text"}]}),
        ]
    )
    factory = FakeFactory(process)

    result = PiRpcClient(make_settings(tmp_path), process_factory=factory).generate("hi")

    requests = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
    assert result == "final text"
    assert requests[0] == {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"model": "test-model"},
    }
    assert requests[1] == {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "chat",
        "params": {"messages": [{"role": "user", "content": "hi"}]},
    }


def test_rejects_non_loopback_pi_base_url_without_starting_process(tmp_path: Path):
    factory = FakeFactory(FakeProcess())
    settings = make_settings(tmp_path, pi_base_url="https://api.example.test/v1")

    with pytest.raises(PiRuntimeError, match="local"):
        PiRpcClient(settings, process_factory=factory).generate("hello")

    assert factory.calls == []


def test_process_start_failure_is_wrapped_and_redacted(tmp_path: Path):
    settings = make_settings(tmp_path)

    def fail_to_start(command: list[str], **kwargs: object) -> FakeProcess:
        raise OSError(f"cannot start {settings.pi_api_key}")

    with pytest.raises(PiRuntimeError) as exc_info:
        PiRpcClient(settings, process_factory=fail_to_start).generate("hello")

    message = str(exc_info.value)
    assert "cannot start" in message
    assert settings.pi_api_key not in message
    assert "[REDACTED]" in message


def test_timeout_is_wrapped_and_process_is_cleaned_up(tmp_path: Path):
    process = FakeProcess(
        [rpc_result(1, {"ok": True})],
        stdout_exc=TimeoutError("read timed out"),
    )
    factory = FakeFactory(process)

    with pytest.raises(PiRuntimeError, match="timed out"):
        PiRpcClient(make_settings(tmp_path), process_factory=factory).generate("hello")

    assert process.terminated is True
    assert process.waited is True


def test_nonzero_exit_includes_redacted_stderr(tmp_path: Path):
    process = FakeProcess(
        [rpc_result(1, {"ok": True})],
        stderr="boom super-secret-key",
        returncode=2,
    )
    factory = FakeFactory(process)

    with pytest.raises(PiRuntimeError) as exc_info:
        PiRpcClient(make_settings(tmp_path), process_factory=factory).generate("hello")

    message = str(exc_info.value)
    assert "exit code 2" in message
    assert "boom" in message
    assert "super-secret-key" not in message
    assert "[REDACTED]" in message
    assert process.waited is True


@pytest.mark.parametrize(
    "line, expected",
    [
        ("not json\n", "invalid JSON"),
        (json.dumps({"jsonrpc": "2.0", "id": 1}) + "\n", "missing result"),
        (json.dumps({"jsonrpc": "2.0", "id": 99, "result": {}}) + "\n", "unexpected id"),
        (json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"message": "bad"}}) + "\n", "bad"),
    ],
)
def test_malformed_json_rpc_response_is_wrapped(
    tmp_path: Path, line: str, expected: str
):
    process = FakeProcess([line])

    with pytest.raises(PiRuntimeError, match=expected):
        PiRpcClient(make_settings(tmp_path), process_factory=FakeFactory(process)).generate(
            "hello"
        )

    assert process.waited is True
