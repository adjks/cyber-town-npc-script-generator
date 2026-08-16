# Local Pi Agent

This directory holds the local Pi coding agent configuration used by the Python backend.

## Setup

1. Install Node.js 22.19.0 or newer.
2. Start a local OpenAI-compatible model server on `http://127.0.0.1:11434/v1`.
3. Copy `models.json.example` to `models.json` and adjust only local model IDs or loopback ports.
4. Install the locked Pi package set without lifecycle scripts:

```sh
npm ci --ignore-scripts
```

Run the install command from this `backend/pi_agent` directory so npm uses the checked-in lock file.

The checked-in defaults are local-only:

- `PI_COMMAND=pi`
- `PI_MODEL=local-model-id`
- `PI_BASE_URL=http://127.0.0.1:11434/v1`
- `PI_API_KEY=local`
- `PI_AGENT_DIR=backend/pi_agent`

The project does not ship with a remote default model. `PI_BASE_URL` must stay on an explicit loopback address such as `127.0.0.1` or `::1`; remote hosts, DNS names, and userinfo in the URL are rejected before Pi starts.

Keep real `models.json` files and credentials untracked. Do not commit local API keys, provider tokens, or machine-specific Pi credentials.

## Runtime contract

The Python backend talks to this local Pi bridge through `PiRpcClient`. Pi is started as a local child process with `pi --mode rpc --no-session`, and Python communicates only over stdin/stdout JSON-RPC. The bridge does not listen on a network port.

Do not enable Pi tools or extensions for this deployment unless the operator has explicitly reviewed and trusted the local environment. The NPC backend sends a completed prompt to Pi; Pi should not receive file, terminal, network, extension, or project-skill access by default.

If Pi is missing, misconfigured, times out, exits, returns invalid JSON, or cannot reach the local model endpoint, the chat API returns HTTP 503 with a sanitized `Pi runtime unavailable` response. Fix the local Pi/model setup and retry; the backend will lazily start a fresh child process on the next request.
