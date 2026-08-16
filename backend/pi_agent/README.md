# Local Pi Agent

This directory holds the local Pi coding agent configuration used by the Python backend.

## Setup

1. Install Node.js 22.19.0 or newer.
2. Start a local OpenAI-compatible model server on `http://127.0.0.1:11434/v1`.
3. Copy `models.json.example` to `models.json` and adjust only local model IDs or loopback ports.
4. Install the Pi package without lifecycle scripts:

```sh
npm install --ignore-scripts
```

The checked-in defaults are local-only:

- `PI_COMMAND=pi`
- `PI_MODEL=local-model-id`
- `PI_BASE_URL=http://127.0.0.1:11434/v1`
- `PI_API_KEY=local`
- `PI_AGENT_DIR=backend/pi_agent`

Keep real `models.json` files and credentials untracked.

The Python backend still keeps its existing LangChain runtime dependencies during Task 1.
Remove them only when Task 3 replaces the runtime with the local Pi bridge.
