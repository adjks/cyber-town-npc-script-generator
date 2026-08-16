from __future__ import annotations

import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
from typing import Any, Callable
from urllib.parse import urlparse

from backend.config import Settings


class PiRuntimeError(RuntimeError):
    """Frontend-safe wrapper for local Pi runtime failures."""


ProcessFactory = Callable[..., Any]


class PiRpcClient:
    """Small JSON-RPC stdio client for the local Pi coding agent."""

    def __init__(
        self,
        settings: Settings,
        *,
        process_factory: ProcessFactory | None = None,
    ) -> None:
        self.settings = settings
        self._process_factory = process_factory or subprocess.Popen
        self._next_id = 1
        self._secrets = tuple(
            value
            for value in (
                settings.pi_api_key,
                settings.llm_api_key,
            )
            if value
        )

    def generate(self, prompt: str) -> str:
        process: Any | None = None
        try:
            self._validate_local_base_url()
            process = self._start_process()
            self._request(
                process,
                "initialize",
                {"model": self.settings.pi_model},
            )
            result = self._request(
                process,
                "chat",
                {"messages": [{"role": "user", "content": prompt}]},
            )
            return self._extract_final_text(result)
        except PiRuntimeError:
            raise
        except TimeoutError as exc:
            raise PiRuntimeError("Pi RPC request timed out") from exc
        except Exception as exc:
            raise PiRuntimeError(self._redact(f"Pi RPC failed: {exc}")) from exc
        finally:
            if process is not None:
                self._cleanup_process(process)

    def _start_process(self) -> Any:
        command = [str(self.settings.pi_command), "--mode", "rpc", "--no-session"]
        return self._process_factory(
            command,
            cwd=Path(self.settings.pi_agent_dir),
            env=self._build_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def _build_env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        for name in ("PATH", "Path", "SYSTEMROOT", "SystemRoot", "COMSPEC", "ComSpec", "PATHEXT"):
            value = os.environ.get(name)
            if value is not None:
                env[name] = value
        env.update(
            {
                "PI_BASE_URL": str(self.settings.pi_base_url),
                "PI_API_KEY": str(self.settings.pi_api_key),
                "PI_MODEL": str(self.settings.pi_model),
            }
        )
        return env

    def _validate_local_base_url(self) -> None:
        parsed = urlparse(str(self.settings.pi_base_url))
        host = (parsed.hostname or "").lower()
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise PiRuntimeError("Pi RPC requires a local PI_BASE_URL")

    def _request(self, process: Any, method: str, params: dict[str, Any]) -> Any:
        self._raise_if_exited(process)
        request_id = self._next_id
        self._next_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }
        self._write_json(process, payload)
        response = self._read_response(process, request_id)
        self._raise_if_exited(process)
        return response

    def _write_json(self, process: Any, payload: dict[str, Any]) -> None:
        try:
            process.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
            process.stdin.flush()
        except Exception as exc:
            raise PiRuntimeError(self._redact(f"failed to write Pi RPC request: {exc}")) from exc

    def _read_response(self, process: Any, request_id: int) -> Any:
        line = self._readline(process)
        if not line:
            self._raise_if_exited(process)
            raise PiRuntimeError("Pi RPC closed stdout without a response")
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            raise PiRuntimeError("Pi RPC returned invalid JSON") from exc

        if message.get("jsonrpc") != "2.0":
            raise PiRuntimeError("Pi RPC returned invalid JSON-RPC")
        if message.get("id") != request_id:
            raise PiRuntimeError(
                f"Pi RPC returned unexpected id {message.get('id')!r}; expected {request_id}"
            )
        if "error" in message:
            error = message["error"]
            detail = error.get("message") if isinstance(error, dict) else str(error)
            raise PiRuntimeError(self._redact(f"Pi RPC error: {detail}"))
        if "result" not in message:
            raise PiRuntimeError("Pi RPC response missing result")
        return message["result"]

    def _readline(self, process: Any) -> str:
        timeout = float(self.settings.pi_timeout_seconds or 30)
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(process.stdout.readline)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            raise TimeoutError("Pi RPC request timed out") from exc
        finally:
            if future.done():
                executor.shutdown(wait=True)

    def _raise_if_exited(self, process: Any) -> None:
        code = process.poll()
        if code is None or code == 0:
            return
        stderr = self._read_stderr(process)
        detail = f"Pi RPC process exited with exit code {code}"
        if stderr:
            detail = f"{detail}: {stderr}"
        raise PiRuntimeError(self._redact(detail))

    def _read_stderr(self, process: Any) -> str:
        stderr = getattr(process, "stderr", None)
        if stderr is None:
            return ""
        try:
            return stderr.read().strip()
        except Exception:
            return ""

    def _extract_final_text(self, result: Any) -> str:
        if isinstance(result, str):
            return result
        if not isinstance(result, dict):
            raise PiRuntimeError("Pi RPC result missing assistant final text")
        direct = result.get("final") or result.get("final_text")
        if isinstance(direct, str):
            return direct

        messages = result.get("messages")
        if isinstance(messages, list):
            for message in reversed(messages):
                if not isinstance(message, dict) or message.get("role") != "assistant":
                    continue
                for key in ("final", "final_text", "content", "text"):
                    value = message.get(key)
                    if isinstance(value, str):
                        return value

        raise PiRuntimeError("Pi RPC result missing assistant final text")

    def _cleanup_process(self, process: Any) -> None:
        try:
            stdin = getattr(process, "stdin", None)
            if stdin is not None:
                stdin.close()
        except Exception:
            pass

        try:
            if process.poll() is None:
                process.terminate()
        except Exception:
            pass

        try:
            process.wait(timeout=2)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=2)
            except Exception:
                pass

    def _redact(self, message: str) -> str:
        redacted = message
        for secret in self._secrets:
            redacted = redacted.replace(secret, "[REDACTED]")
        return redacted
