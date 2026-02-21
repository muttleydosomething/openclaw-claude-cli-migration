# OpenClaw → Claude Code CLI Migration Tool

Migrate your [OpenClaw](https://openclaw.ai) Gateway configuration from direct Anthropic API/OAuth authentication to routing through Claude Code CLI — ensuring compliance with Anthropic's updated Terms of Service.

## Why This Exists

On **February 19, 2026**, Anthropic updated their Terms of Service to explicitly prohibit the use of OAuth tokens in third-party tools. OpenClaw installations that route requests directly through Anthropic's API using OAuth tokens (`anthropic:manual` profiles) are no longer compliant.

The solution is straightforward: OpenClaw has a built-in `claude-cli` backend that routes model requests through the Claude Code CLI, which uses your Claude Code subscription. This is fully compliant — you're using Claude Code, which is the product you're paying for, and OpenClaw simply orchestrates the conversations.

This tool automates the configuration changes required for that migration.

## What It Does

1. **Detects** your OpenClaw config and Claude Code installation
2. **Backs up** your current `openclaw.json` (timestamped, always)
3. **Adds** a `cliBackends.claude-cli` configuration block pointing to your Claude Code binary
4. **Switches** the default primary model from `anthropic/*` to `claude-cli/*`
5. **Removes** per-agent Anthropic model overrides so they inherit the new defaults
6. **Optionally removes** OAuth auth profiles (`anthropic:manual`, etc.)
7. **Verifies** the migration was applied correctly

## Prerequisites

- **Claude Code** installed and authenticated
  ```bash
  npm install -g @anthropic-ai/claude-code
  claude   # Follow auth prompts if needed
  ```
- **OpenClaw Gateway** with an existing `openclaw.json` configuration
- **Python 3.10+**

## Usage

### Preview changes (dry run)
```bash
python3 migrate-to-claude-cli.py --dry-run
```

### Run the migration
```bash
python3 migrate-to-claude-cli.py
```

### Skip confirmation prompt
```bash
python3 migrate-to-claude-cli.py --yes
```

### Custom paths
```bash
python3 migrate-to-claude-cli.py --config /path/to/openclaw.json --claude-path /usr/local/bin/claude
```

### Keep OAuth profiles (not recommended)
```bash
python3 migrate-to-claude-cli.py --no-remove-oauth
```

### Keep per-agent model overrides
```bash
python3 migrate-to-claude-cli.py --no-strip-agents
```

## What Changes in Your Config

### Before
```json
{
  "agents": {
    "defaults": {
      "model": {
        "primary": "anthropic/claude-sonnet-4-6"
      }
    },
    "list": [
      { "id": "my-agent", "model": "anthropic/claude-sonnet-4-6" }
    ]
  },
  "auth": {
    "profiles": {
      "anthropic:manual": { "provider": "anthropic", "mode": "oauth_token" }
    }
  }
}
```

### After
```json
{
  "cliBackends": {
    "claude-cli": {
      "command": "/usr/bin/claude",
      "args": ["--dangerously-skip-permissions"],
      "modelArg": "--model",
      "modelAliases": {
        "sonnet-4-6": "claude-sonnet-4-6",
        "opus-4-6": "claude-opus-4-6",
        "haiku-4-5": "claude-haiku-4-5"
      }
    }
  },
  "agents": {
    "defaults": {
      "model": {
        "primary": "claude-cli/sonnet-4-6"
      }
    },
    "list": [
      { "id": "my-agent" }
    ]
  },
  "auth": {
    "profiles": {}
  }
}
```

Key changes:
- **`cliBackends.claude-cli`** added — tells OpenClaw how to invoke Claude Code
- **Primary model** changed from `anthropic/claude-sonnet-4-6` to `claude-cli/sonnet-4-6`
- **Agent model overrides** removed — agents inherit the new default
- **OAuth profile** removed — no longer needed or permitted

## How It Works Under the Hood

When OpenClaw sees a model prefixed with `claude-cli/`, it:

1. Looks up the `cliBackends.claude-cli` configuration
2. Resolves the model suffix (e.g. `sonnet-4-6`) through `modelAliases` to get the Claude Code model name (e.g. `claude-sonnet-4-6`)
3. Invokes: `/usr/bin/claude --dangerously-skip-permissions --model claude-sonnet-4-6`
4. Streams the response back through the normal chat pipeline

Your agents, memory systems, tools, and sub-agent routing all continue to work exactly as before. Only the model invocation path changes.

## Fallback Models

Your existing fallback models (free tiers, etc.) are left untouched. Only `anthropic/*` primary models are migrated. A typical post-migration config might look like:

```json
"model": {
  "primary": "claude-cli/sonnet-4-6",
  "fallbacks": [
    "nvidia-nim/moonshotai/kimi-k2.5",
    "openrouter-free/meta-llama/llama-3.3-70b-instruct:free"
  ]
}
```

## Reverting

Every migration creates a timestamped backup:

```bash
# Your backup
~/.openclaw/openclaw.json.pre-claude-cli-20260221-234500.json

# To revert
cp ~/.openclaw/openclaw.json.pre-claude-cli-20260221-234500.json ~/.openclaw/openclaw.json
```

OpenClaw hot-reloads config changes, so the revert takes effect immediately.

## Troubleshooting

### Claude Code not found
```bash
# Install globally
npm install -g @anthropic-ai/claude-code

# If installed but not in PATH, specify manually
python3 migrate-to-claude-cli.py --claude-path $(which claude)
```

### Claude Code not authenticated
```bash
claude  # Opens auth flow in browser
```

### Agent responses timing out
Claude Code's agent loop can take longer than direct API calls, especially for complex queries. If you see timeouts, increase the streaming timeout in your frontend or OpenClaw config.

### Responses falling through to fallback models
Check that `modelAliases` maps your model suffixes correctly. The alias maps the OpenClaw model suffix to the exact `--model` argument Claude Code expects:

```json
"modelAliases": {
  "sonnet-4-6": "claude-sonnet-4-6"
}
```

### OpenClaw didn't pick up changes
OpenClaw usually hot-reloads, but if not:
```bash
systemctl --user restart openclaw-gateway
```

## License

MIT

## Credits

Built by Watson & Holmes during the Hailstorm project — a digital sovereignty platform.

Tested against OpenClaw 2026.2.17 with Claude Code 2.1.50+.
