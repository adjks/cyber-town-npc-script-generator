from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings
from backend.provider.pi_rpc import PiRpcClient, PiRuntimeError


class FakeStdout:
    def __init__(
        self,
        lines: list[str] | None = None,
        exc: Exception | None = None,
        block: bool = False,
    ):
        self._lines = list(lines or [])
        self._exc = exc
        self._block = block
        self._released = threading.Event()

    def readline(self) -> str:
        if self._exc is not None:
            raise self._exc
        if self._block:
            self._released.wait()
            return ""
        if not self._lines:
            return ""
        return self._lines.pop(0)

    def close(self) -> None:
        self._released.set()


class ConcurrentReadGuardStdout:
    def __init__(self, lines: list[str], *, guard_after_reads: int):
        self._lines = list(lines)
        self._guard_after_reads = guard_after_reads
        self._read_count = 0
        self._active_guarded_read = False
        self._lock = threading.Lock()

    def readline(self) -> str:
        with self._lock:
            self._read_count += 1
            read_count = self._read_count
            if read_count > self._guard_after_reads:
                if self._active_guarded_read:
                    raise RuntimeError("concurrent stdout read")
                self._active_guarded_read = True
        try:
            if read_count > self._guard_after_reads:
                time.sleep(0.05)
            if not self._lines:
                return ""
            return self._lines.pop(0)
        finally:
            if read_count > self._guard_after_reads:
                with self._lock:
                    self._active_guarded_read = False

    def close(self) -> None:
        pass


class RecordingStdin(io.StringIO):
    def __init__(self):
        super().__init__()
        self.close_requested = False

    def close(self) -> None:
        self.close_requested = True


class FakeStderr:
    def __init__(self, lines: list[str] | None = None):
        self._lines = list(lines or [])
        self.closed = False

    def readline(self) -> str:
        if self._lines:
            return self._lines.pop(0)
        time.sleep(0.001)
        return ""

    def close(self) -> None:
        self.closed = True


class FakeProcess:
    def __init__(
        self,
        stdout_lines: list[str] | None = None,
        stderr: str = "",
        stderr_lines: list[str] | None = None,
        returncode: int | None = None,
        stdout_exc: Exception | None = None,
        stdout_blocks: bool = False,
    ):
        self.stdin = RecordingStdin()
        self.stdout = FakeStdout(stdout_lines, stdout_exc, stdout_blocks)
        self.stderr = FakeStderr(stderr_lines) if stderr_lines is not None else io.StringIO(stderr)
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
        self.stdout.close()
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.stdout.close()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self.stdout.close()


class GuardedReadProcess(FakeProcess):
    def __init__(self, stdout_lines: list[str], *, guard_after_reads: int):
        super().__init__([])
        self.stdout = ConcurrentReadGuardStdout(
            stdout_lines, guard_after_reads=guard_after_reads
        )


class FakeFactory:
    def __init__(self, process: FakeProcess | list[FakeProcess]):
        self.processes = process if isinstance(process, list) else [process]
        self.calls: list[dict[str, object]] = []

    def __call__(self, command: list[str], **kwargs: object) -> FakeProcess:
        self.calls.append({"command": command, **kwargs})
        return self.processes.pop(0)


def rpc_result(request_id: int, result: object) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n"


def rpc_notification(method: str = "$/progress") -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": {}}) + "\n"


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


def local_pi_bin(pi_agent_dir: Path, name: str = "pi") -> str:
    command = pi_agent_dir / "node_modules" / ".bin" / name
    if sys.platform == "win32":
        command = command.with_suffix(".cmd")
    return str(command)


def test_lazy_starts_pi_with_strict_rpc_args_cwd_and_secret_env(tmp_path: Path):
    process = FakeProcess([rpc_result(1, {"ok": True}), rpc_result(2, {"final": "hi"})])
    factory = FakeFactory(process)
    settings = make_settings(tmp_path)
    client = PiRpcClient(settings, process_factory=factory)

    assert factory.calls == []

    result = client.generate("hello")

    assert result == "hi"
    assert factory.calls[0]["command"] == [
        local_pi_bin(settings.pi_agent_dir, "local-pi"),
        "--mode",
        "rpc",
        "--no-session",
        "--no-tools",
        "--no-extensions",
        "--no-skills",
        "--no-prompt-templates",
        "--no-themes",
        "--no-context-files",
    ]
    assert factory.calls[0]["cwd"] == settings.pi_agent_dir
    env = factory.calls[0]["env"]
    assert env["PI_BASE_URL"] == "http://127.0.0.1:11434/v1"
    assert env["PI_API_KEY"] == "super-secret-key"
    assert env["PI_MODEL"] == "test-model"
    assert "http_proxy" not in {key.lower() for key in env}
    assert process.stdin.close_requested is False
    assert process.terminated is False
    assert process.waited is False

    client.close()

    assert process.stdin.close_requested is True
    assert process.terminated is True
    assert process.waited is True


def test_default_runtime_starts_locked_local_pi_bin_with_disabled_resources(
    tmp_path: Path,
):
    process = FakeProcess([rpc_result(1, {"ok": True}), rpc_result(2, {"final": "hi"})])
    factory = FakeFactory(process)
    settings = Settings(
        backend_dir=tmp_path,
        pi_timeout_seconds=1,
        pi_model="test-model",
        pi_base_url="http://127.0.0.1:11434/v1",
        pi_api_key="super-secret-key",
    )

    result = PiRpcClient(settings, process_factory=factory).generate("hello")

    assert result == "hi"
    assert factory.calls[0]["command"] == [
        local_pi_bin(settings.pi_agent_dir),
        "--mode",
        "rpc",
        "--no-session",
        "--no-tools",
        "--no-extensions",
        "--no-skills",
        "--no-prompt-templates",
        "--no-themes",
        "--no-context-files",
    ]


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


def test_json_rpc_notifications_are_ignored_until_matching_response(tmp_path: Path):
    process = FakeProcess(
        [
            rpc_notification(),
            rpc_result(1, {"session": "ready"}),
            json.dumps({"jsonrpc": "2.0", "id": None, "method": "$/progress"}) + "\n",
            rpc_result(2, {"final": "after notification"}),
        ]
    )

    result = PiRpcClient(
        make_settings(tmp_path), process_factory=FakeFactory(process)
    ).generate("hi")

    assert result == "after notification"


def test_stderr_is_drained_while_stdout_response_is_read(tmp_path: Path):
    process = FakeProcess(
        [rpc_result(1, {"ok": True}), rpc_result(2, {"final": "hi"})],
        stderr_lines=["progress 1\n", "progress 2\n"],
    )
    client = PiRpcClient(make_settings(tmp_path), process_factory=FakeFactory(process))

    assert client.generate("hello") == "hi"

    client.close()
    assert process.stderr.closed is True


def test_reuses_initialized_process_across_generate_calls(tmp_path: Path):
    process = FakeProcess(
        [
            rpc_result(1, {"ok": True}),
            rpc_result(2, {"final": "one"}),
            rpc_result(3, {"final": "two"}),
        ]
    )
    factory = FakeFactory(process)
    client = PiRpcClient(make_settings(tmp_path), process_factory=factory)

    assert client.generate("first") == "one"
    assert client.generate("second") == "two"

    requests = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
    assert [request["method"] for request in requests] == ["initialize", "chat", "chat"]
    assert len(factory.calls) == 1


def test_shared_client_serializes_concurrent_generate_calls(tmp_path: Path):
    process = GuardedReadProcess(
        [
            rpc_result(1, {"ok": True}),
            rpc_result(2, {"final": "warmup"}),
            rpc_result(3, {"final": "one"}),
            rpc_result(4, {"final": "two"}),
        ],
        guard_after_reads=2,
    )
    factory = FakeFactory(process)
    client = PiRpcClient(make_settings(tmp_path), process_factory=factory)

    assert client.generate("warmup") == "warmup"

    barrier = threading.Barrier(3)
    results: dict[str, str] = {}
    errors: list[BaseException] = []

    def call_generate(name: str, prompt: str) -> None:
        try:
            barrier.wait(timeout=1)
            results[name] = client.generate(prompt)
        except BaseException as exc:
            errors.append(exc)

    first = threading.Thread(target=call_generate, args=("first", "alpha"))
    second = threading.Thread(target=call_generate, args=("second", "beta"))
    first.start()
    second.start()
    barrier.wait(timeout=1)
    first.join(timeout=2)
    second.join(timeout=2)

    assert not first.is_alive()
    assert not second.is_alive()
    assert errors == []
    assert sorted(results.values()) == ["one", "two"]
    requests = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
    assert [request["method"] for request in requests] == [
        "initialize",
        "chat",
        "chat",
        "chat",
    ]
    assert len(factory.calls) == 1


def test_close_is_idempotent(tmp_path: Path):
    process = FakeProcess([rpc_result(1, {"ok": True}), rpc_result(2, {"final": "hi"})])
    client = PiRpcClient(make_settings(tmp_path), process_factory=FakeFactory(process))

    assert client.generate("hello") == "hi"
    client.close()
    client.close()

    assert process.terminated is True
    assert process.waited is True


def test_shutdown_is_permanent_and_does_not_start_process(tmp_path: Path):
    factory = FakeFactory(FakeProcess([rpc_result(1, {"ok": True})]))
    client = PiRpcClient(make_settings(tmp_path), process_factory=factory)

    client.shutdown()
    client.shutdown()

    with pytest.raises(PiRuntimeError, match="shut down"):
        client.generate("hello")

    assert factory.calls == []


def test_shutdown_after_generate_prevents_process_restart(tmp_path: Path):
    first = FakeProcess([rpc_result(1, {"ok": True}), rpc_result(2, {"final": "hi"})])
    second = FakeProcess([rpc_result(3, {"ok": True}), rpc_result(4, {"final": "again"})])
    factory = FakeFactory([first, second])
    client = PiRpcClient(make_settings(tmp_path), process_factory=factory)

    assert client.generate("hello") == "hi"
    client.shutdown()

    with pytest.raises(PiRuntimeError, match="shut down"):
        client.generate("again")

    assert len(factory.calls) == 1
    assert first.terminated is True
    assert first.waited is True


def test_eof_closes_process_and_next_generate_restarts(tmp_path: Path):
    first = FakeProcess([rpc_result(1, {"ok": True})])
    second = FakeProcess([rpc_result(3, {"ok": True}), rpc_result(4, {"final": "restarted"})])
    factory = FakeFactory([first, second])
    client = PiRpcClient(make_settings(tmp_path), process_factory=factory)

    with pytest.raises(PiRuntimeError, match="closed stdout"):
        client.generate("first")

    assert first.terminated is True
    assert first.waited is True
    assert client.generate("second") == "restarted"
    assert len(factory.calls) == 2


def test_rejects_non_loopback_pi_base_url_without_starting_process(tmp_path: Path):
    factory = FakeFactory(FakeProcess())
    settings = make_settings(tmp_path, pi_base_url="https://api.example.test/v1")

    with pytest.raises(PiRuntimeError, match="local"):
        PiRpcClient(settings, process_factory=factory).generate("hello")

    assert factory.calls == []


@pytest.mark.parametrize(
    "pi_base_url",
    [
        "ftp://127.0.0.1/v1",
        "http://localhost:11434/v1",
        "http://user:pass@127.0.0.1:11434/v1",
    ],
)
def test_rejects_unsafe_pi_base_url_forms(tmp_path: Path, pi_base_url: str):
    factory = FakeFactory(FakeProcess())
    settings = make_settings(tmp_path, pi_base_url=pi_base_url)

    with pytest.raises(PiRuntimeError):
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


def test_real_blocking_read_timeout_closes_process_without_reuse(tmp_path: Path):
    process = FakeProcess(stdout_blocks=True)
    factory = FakeFactory(process)
    settings = make_settings(tmp_path, pi_timeout_seconds=0.01)
    client = PiRpcClient(settings, process_factory=factory)

    with pytest.raises(PiRuntimeError, match="timed out"):
        client.generate("hello")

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
