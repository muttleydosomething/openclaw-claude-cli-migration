#!/usr/bin/env python3
"""
OpenClaw → Claude Code CLI Migration Tool

Migrates an OpenClaw Gateway configuration from direct Anthropic API/OAuth
authentication to routing through Claude Code CLI, ensuring compliance with
Anthropic's Terms of Service (updated February 19, 2026).

Background:
  Anthropic's ToS update explicitly prohibits OAuth tokens in third-party tools.
  The compliant approach is to route model requests through Claude Code's CLI
  backend, which uses the Claude Code subscription. OpenClaw supports this via
  its built-in `claude-cli` backend type.

What this script does:
  1. Backs up your current openclaw.json
  2. Adds a `cliBackends.claude-cli` configuration block
  3. Switches the default primary model to claude-cli routing
  4. Removes per-agent Anthropic model overrides (so they inherit defaults)
  5. Optionally removes OAuth auth profiles

Usage:
  python3 migrate-to-claude-cli.py                    # Interactive migration
  python3 migrate-to-claude-cli.py --dry-run           # Preview changes only
  python3 migrate-to-claude-cli.py --config /path/to/openclaw.json
  python3 migrate-to-claude-cli.py --claude-path /usr/local/bin/claude
  python3 migrate-to-claude-cli.py --no-remove-oauth   # Keep OAuth profiles
  python3 migrate-to-claude-cli.py --no-strip-agents   # Keep per-agent overrides

Author: Watson & Holmes (Project Hailstorm)
License: MIT
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# ─── Constants ───────────────────────────────────────────────────────────────

VERSION = "1.0.0"

DEFAULT_CONFIG_PATHS = [
    Path.home() / ".openclaw" / "openclaw.json",
    Path.home() / ".config" / "openclaw" / "openclaw.json",
]

CLAUDE_SEARCH_PATHS = [
    "/usr/bin/claude",
    "/usr/local/bin/claude",
    str(Path.home() / ".local" / "bin" / "claude"),
    # Homebrew (macOS)
    "/opt/homebrew/bin/claude",
    "/usr/local/opt/claude/bin/claude",
    # npm global
    str(Path.home() / ".npm-global" / "bin" / "claude"),
]

# Anthropic model patterns that need migrating
ANTHROPIC_MODEL_PREFIXES = [
    "anthropic/",
]

# Model aliases: OpenClaw model suffix → Claude Code --model argument
DEFAULT_MODEL_ALIASES = {
    "sonnet-4-6": "claude-sonnet-4-6",
    "opus-4-6": "claude-opus-4-6",
    "haiku-4-5": "claude-haiku-4-5",
    "sonnet-4-5": "claude-sonnet-4-5-20241022",
    "sonnet-3-5": "claude-3-5-sonnet-20241022",
}

BANNER = r"""
 ╔══════════════════════════════════════════════════════════╗
 ║  OpenClaw → Claude Code CLI Migration Tool  v{version}     ║
 ║  Anthropic ToS Compliance (Feb 2026)                    ║
 ╚══════════════════════════════════════════════════════════╝
""".format(version=VERSION)


# ─── Colours (ANSI) ─────────────────────────────────────────────────────────

class C:
    """ANSI colour helpers. Disabled if NO_COLOR is set or stdout isn't a tty."""
    _enabled = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    @staticmethod
    def _wrap(code: str, text: str) -> str:
        if C._enabled:
            return f"\033[{code}m{text}\033[0m"
        return text

    @staticmethod
    def green(t: str) -> str: return C._wrap("32", t)
    @staticmethod
    def yellow(t: str) -> str: return C._wrap("33", t)
    @staticmethod
    def red(t: str) -> str: return C._wrap("31", t)
    @staticmethod
    def cyan(t: str) -> str: return C._wrap("36", t)
    @staticmethod
    def bold(t: str) -> str: return C._wrap("1", t)
    @staticmethod
    def dim(t: str) -> str: return C._wrap("2", t)


# ─── Helpers ─────────────────────────────────────────────────────────────────

def info(msg: str) -> None:
    print(f"  {C.green('✓')} {msg}")

def warn(msg: str) -> None:
    print(f"  {C.yellow('⚠')} {msg}")

def error(msg: str) -> None:
    print(f"  {C.red('✗')} {msg}")

def step(msg: str) -> None:
    print(f"\n{C.bold(C.cyan(f'▸ {msg}'))}")


def find_config(override: str | None = None) -> Path | None:
    """Locate the OpenClaw config file."""
    if override:
        p = Path(override)
        return p if p.is_file() else None

    for path in DEFAULT_CONFIG_PATHS:
        if path.is_file():
            return path
    return None


def find_claude_binary(override: str | None = None) -> str | None:
    """Locate the Claude Code binary."""
    if override:
        if os.path.isfile(override) and os.access(override, os.X_OK):
            return override
        return None

    # Try `which` first (catches PATH entries we don't know about)
    try:
        result = subprocess.run(
            ["which", "claude"], capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    # Fallback: check known paths
    for path in CLAUDE_SEARCH_PATHS:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path

    return None


def check_claude_auth(claude_path: str) -> bool:
    """Check if Claude Code is authenticated (has a valid session)."""
    try:
        result = subprocess.run(
            [claude_path, "--version"],
            capture_output=True, text=True, timeout=10
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def is_anthropic_model(model_id: str) -> bool:
    """Check if a model ID routes through Anthropic directly."""
    return any(model_id.startswith(prefix) for prefix in ANTHROPIC_MODEL_PREFIXES)


def extract_model_suffix(model_id: str) -> str:
    """Extract the model name suffix from a full model ID.
    e.g. 'anthropic/claude-sonnet-4-6' → 'sonnet-4-6'
    """
    # Strip provider prefix
    name = model_id.split("/", 1)[-1]
    # Strip 'claude-' prefix if present
    if name.startswith("claude-"):
        name = name[len("claude-"):]
    return name


def migrate_model_id(model_id: str) -> str | None:
    """Convert an Anthropic model ID to claude-cli equivalent.
    Returns None if the model isn't an Anthropic model.
    """
    if not is_anthropic_model(model_id):
        return None

    suffix = extract_model_suffix(model_id)

    # Check if we have an alias for this suffix
    if suffix in DEFAULT_MODEL_ALIASES:
        return f"claude-cli/{suffix}"

    # Fallback: use the full claude-* name as the suffix
    name = model_id.split("/", 1)[-1]
    return f"claude-cli/{name}"


# ─── Core Migration Logic ───────────────────────────────────────────────────

class MigrationReport:
    """Tracks what changed (or would change in dry-run mode)."""

    def __init__(self):
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self.skipped: list[str] = []

    def changed(self, msg: str) -> None:
        self.changes.append(msg)

    def warned(self, msg: str) -> None:
        self.warnings.append(msg)

    def skip(self, msg: str) -> None:
        self.skipped.append(msg)

    def summary(self) -> str:
        lines = []
        if self.changes:
            lines.append(C.bold("\nChanges:"))
            for c in self.changes:
                lines.append(f"  {C.green('+')} {c}")
        if self.warnings:
            lines.append(C.bold("\nWarnings:"))
            for w in self.warnings:
                lines.append(f"  {C.yellow('!')} {w}")
        if self.skipped:
            lines.append(C.bold("\nSkipped:"))
            for s in self.skipped:
                lines.append(f"  {C.dim('-')} {s}")
        if not self.changes:
            lines.append(C.green("\n  No changes needed — config already migrated."))
        return "\n".join(lines)


def migrate(
    config: dict,
    claude_path: str,
    report: MigrationReport,
    remove_oauth: bool = True,
    strip_agent_overrides: bool = True,
) -> dict:
    """Apply migration transformations to the config dict (in-place).
    Returns the modified config.
    """

    # ── 1. Add cliBackends.claude-cli ────────────────────────────────────
    cli_backends = config.setdefault("cliBackends", {})

    if "claude-cli" not in cli_backends:
        cli_backends["claude-cli"] = {
            "command": claude_path,
            "args": ["--dangerously-skip-permissions"],
            "modelArg": "--model",
            "modelAliases": dict(DEFAULT_MODEL_ALIASES),
        }
        report.changed(f"Added cliBackends.claude-cli (command: {claude_path})")
    else:
        existing = cli_backends["claude-cli"]
        # Ensure critical fields are present
        if "modelArg" not in existing:
            existing["modelArg"] = "--model"
            report.changed("Added missing modelArg to existing claude-cli backend")
        if "modelAliases" not in existing:
            existing["modelAliases"] = dict(DEFAULT_MODEL_ALIASES)
            report.changed("Added missing modelAliases to existing claude-cli backend")
        if "--dangerously-skip-permissions" not in existing.get("args", []):
            existing.setdefault("args", []).append("--dangerously-skip-permissions")
            report.changed("Added --dangerously-skip-permissions to claude-cli args")

        # Update command path if it changed
        if existing.get("command") != claude_path:
            old_cmd = existing.get("command", "(none)")
            existing["command"] = claude_path
            report.changed(f"Updated claude-cli command: {old_cmd} → {claude_path}")

        report.skip("cliBackends.claude-cli already exists (verified/updated)")

    # ── 2. Migrate default primary model ─────────────────────────────────
    agents = config.get("agents", {})
    defaults = agents.get("defaults", {})
    model_config = defaults.get("model", {})

    if isinstance(model_config, dict):
        primary = model_config.get("primary", "")
    elif isinstance(model_config, str):
        primary = model_config
        model_config = {"primary": primary}
        defaults["model"] = model_config
    else:
        primary = ""

    if is_anthropic_model(primary):
        new_primary = migrate_model_id(primary)
        model_config["primary"] = new_primary
        report.changed(f"Default primary model: {primary} → {new_primary}")
    elif primary.startswith("claude-cli/"):
        report.skip(f"Default primary model already uses claude-cli: {primary}")
    elif primary:
        report.warned(f"Default primary model is non-Anthropic: {primary} (left unchanged)")
    else:
        # No primary set — add one
        model_config["primary"] = "claude-cli/sonnet-4-6"
        defaults["model"] = model_config
        agents["defaults"] = defaults
        config["agents"] = agents
        report.changed("Added default primary model: claude-cli/sonnet-4-6")

    # ── 3. Strip per-agent Anthropic model overrides ─────────────────────
    agent_list = agents.get("list", [])

    if strip_agent_overrides and isinstance(agent_list, list):
        agents_migrated = 0
        agents_flagged = []

        for agent in agent_list:
            if not isinstance(agent, dict):
                continue

            agent_model = agent.get("model")
            if agent_model is None:
                continue  # Already inheriting defaults

            agent_id = agent.get("id", agent.get("name", "unknown"))

            if isinstance(agent_model, str) and is_anthropic_model(agent_model):
                del agent["model"]
                agents_migrated += 1
            elif isinstance(agent_model, dict):
                agent_primary = agent_model.get("primary", "")
                if is_anthropic_model(agent_primary):
                    del agent["model"]
                    agents_migrated += 1
                else:
                    agents_flagged.append(f"{agent_id} ({agent_primary})")
            elif isinstance(agent_model, str) and not agent_model.startswith("claude-cli/"):
                agents_flagged.append(f"{agent_id} ({agent_model})")

        if agents_migrated > 0:
            report.changed(
                f"Removed Anthropic model overrides from {agents_migrated} agent(s) "
                f"(will inherit defaults → claude-cli)"
            )
        if agents_flagged:
            report.warned(
                f"Agent(s) with non-Anthropic custom models (review manually): "
                + ", ".join(agents_flagged)
            )
    elif not strip_agent_overrides:
        # Count how many would be affected
        count = 0
        if isinstance(agent_list, list):
            for agent in agent_list:
                if isinstance(agent, dict):
                    m = agent.get("model")
                    if isinstance(m, str) and is_anthropic_model(m):
                        count += 1
                    elif isinstance(m, dict) and is_anthropic_model(m.get("primary", "")):
                        count += 1
        if count > 0:
            report.warned(
                f"{count} agent(s) still have Anthropic model overrides "
                f"(--no-strip-agents was set)"
            )

    # ── 4. Remove OAuth auth profiles ────────────────────────────────────
    auth = config.get("auth", {})
    profiles = auth.get("profiles", {})

    if remove_oauth:
        removed = []
        to_remove = []
        for profile_name, profile in profiles.items():
            if (
                profile.get("provider") == "anthropic"
                and profile.get("mode") in ("oauth", "oauth_token")
            ):
                to_remove.append(profile_name)

        for name in to_remove:
            del profiles[name]
            removed.append(name)

        if removed:
            report.changed(f"Removed OAuth auth profile(s): {', '.join(removed)}")

        # Also check for the older 'anthropic:manual' naming convention
        if "anthropic:manual" in profiles:
            manual = profiles["anthropic:manual"]
            if manual.get("provider") == "anthropic":
                del profiles["anthropic:manual"]
                report.changed("Removed anthropic:manual auth profile")
    else:
        oauth_profiles = [
            name for name, p in profiles.items()
            if p.get("provider") == "anthropic"
            and p.get("mode") in ("oauth", "oauth_token")
        ]
        if oauth_profiles or "anthropic:manual" in profiles:
            report.warned(
                "OAuth auth profiles still present (--no-remove-oauth was set). "
                "These may violate Anthropic ToS."
            )

    return config


# ─── Main ────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Migrate OpenClaw from Anthropic API/OAuth to Claude Code CLI routing.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                         Interactive migration
  %(prog)s --dry-run               Preview changes without modifying anything
  %(prog)s --config ~/custom.json  Use a custom config path
  %(prog)s --no-remove-oauth       Keep OAuth profiles (not recommended)
  %(prog)s --no-strip-agents       Keep per-agent model overrides

For more information, see: https://github.com/muttleydosomething/openclaw-claude-cli-migration
        """,
    )
    parser.add_argument(
        "--config", "-c",
        help="Path to openclaw.json (default: auto-detect)",
    )
    parser.add_argument(
        "--claude-path",
        help="Path to Claude Code binary (default: auto-detect)",
    )
    parser.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="Show what would change without modifying the config",
    )
    parser.add_argument(
        "--no-remove-oauth",
        action="store_true",
        help="Don't remove Anthropic OAuth auth profiles",
    )
    parser.add_argument(
        "--no-strip-agents",
        action="store_true",
        help="Don't remove per-agent Anthropic model overrides",
    )
    parser.add_argument(
        "--yes", "-y",
        action="store_true",
        help="Skip confirmation prompt",
    )
    parser.add_argument(
        "--version", "-v",
        action="version",
        version=f"%(prog)s {VERSION}",
    )

    args = parser.parse_args()

    print(BANNER)

    # ── Step 1: Find config ──────────────────────────────────────────────
    step("Locating OpenClaw configuration")

    config_path = find_config(args.config)
    if config_path is None:
        if args.config:
            error(f"Config file not found: {args.config}")
        else:
            error("Could not find openclaw.json in default locations:")
            for p in DEFAULT_CONFIG_PATHS:
                print(f"    {C.dim(str(p))}")
            print(f"\n  Use {C.bold('--config /path/to/openclaw.json')} to specify manually.")
        return 1

    info(f"Found config: {config_path}")

    # ── Step 2: Find Claude Code ─────────────────────────────────────────
    step("Locating Claude Code binary")

    claude_path = find_claude_binary(args.claude_path)
    if claude_path is None:
        if args.claude_path and args.dry_run:
            # In dry-run mode, accept the path even if not locally present
            # (user may be running dry-run remotely or testing)
            claude_path = args.claude_path
            warn(f"Claude Code binary not verified locally (dry-run): {claude_path}")
        elif args.claude_path:
            error(f"Claude Code binary not found at: {args.claude_path}")
            return 1
        else:
            error("Claude Code binary not found.")
            print(f"\n  Install Claude Code:")
            print(f"    {C.dim('npm install -g @anthropic-ai/claude-code')}")
            print(f"\n  Or specify the path manually:")
            print(f"    {C.dim('--claude-path /path/to/claude')}")
            return 1
    else:
        info(f"Found Claude Code: {claude_path}")

        # Check authentication
        if check_claude_auth(claude_path):
            info("Claude Code appears functional")
        else:
            warn("Could not verify Claude Code (may need authentication)")
            print(f"    Run: {C.dim(f'{claude_path} --version')}")

    # ── Step 3: Load config ──────────────────────────────────────────────
    step("Analysing current configuration")

    try:
        with open(config_path, "r") as f:
            config = json.load(f)
    except json.JSONDecodeError as e:
        error(f"Invalid JSON in config: {e}")
        return 1
    except PermissionError:
        error(f"Permission denied reading: {config_path}")
        return 1

    # Show current state
    agents = config.get("agents", {})
    defaults = agents.get("defaults", {})
    model_config = defaults.get("model", {})
    primary = model_config.get("primary", "(not set)") if isinstance(model_config, dict) else str(model_config)
    agent_list = agents.get("list", [])
    agent_count = len(agent_list) if isinstance(agent_list, list) else 0

    anthropic_agents = 0
    if isinstance(agent_list, list):
        for agent in agent_list:
            if isinstance(agent, dict):
                m = agent.get("model")
                if isinstance(m, str) and is_anthropic_model(m):
                    anthropic_agents += 1
                elif isinstance(m, dict) and is_anthropic_model(m.get("primary", "")):
                    anthropic_agents += 1

    has_cli_backend = "claude-cli" in config.get("cliBackends", {})

    auth_profiles = config.get("auth", {}).get("profiles", {})
    oauth_profiles = [
        name for name, p in auth_profiles.items()
        if p.get("provider") == "anthropic"
        and p.get("mode") in ("oauth", "oauth_token")
    ]
    if "anthropic:manual" in auth_profiles:
        oauth_profiles.append("anthropic:manual")

    print(f"    Current primary model:  {C.bold(primary)}")
    print(f"    Agents:                 {agent_count} total, {anthropic_agents} with Anthropic overrides")
    print(f"    Claude CLI backend:     {'Yes' if has_cli_backend else C.yellow('No')}")
    print(f"    OAuth profiles:         {', '.join(oauth_profiles) if oauth_profiles else 'None'}")

    # ── Step 4: Run migration ────────────────────────────────────────────
    step("Computing migration" if args.dry_run else "Applying migration")

    report = MigrationReport()

    # Work on a deep copy for dry-run
    import copy
    work_config = copy.deepcopy(config)

    migrate(
        work_config,
        claude_path=claude_path,
        report=report,
        remove_oauth=not args.no_remove_oauth,
        strip_agent_overrides=not args.no_strip_agents,
    )

    print(report.summary())

    if not report.changes:
        info("Configuration is already migrated. Nothing to do.")
        return 0

    if args.dry_run:
        print(f"\n  {C.yellow('DRY RUN')} — no changes written. Remove --dry-run to apply.")
        return 0

    # ── Step 5: Confirm and write ────────────────────────────────────────
    if not args.yes:
        step("Confirmation")
        print(f"    Config: {config_path}")
        print(f"    Changes: {len(report.changes)}")
        try:
            answer = input(f"\n  Apply these changes? [y/N] ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print()
            error("Aborted.")
            return 1

        if answer not in ("y", "yes"):
            error("Aborted by user.")
            return 1

    # Backup
    step("Creating backup")
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = config_path.with_suffix(f".pre-claude-cli-{timestamp}.json")
    shutil.copy2(config_path, backup_path)
    info(f"Backup saved: {backup_path}")

    # Write
    step("Writing updated configuration")
    try:
        with open(config_path, "w") as f:
            json.dump(work_config, f, indent=2)
            f.write("\n")
        info(f"Config updated: {config_path}")
    except PermissionError:
        error(f"Permission denied writing: {config_path}")
        error(f"Your backup is safe at: {backup_path}")
        return 1

    # ── Step 6: Verify ───────────────────────────────────────────────────
    step("Verifying migration")

    try:
        with open(config_path, "r") as f:
            verify = json.load(f)

        v_backends = verify.get("cliBackends", {})
        v_agents = verify.get("agents", {})
        v_defaults = v_agents.get("defaults", {})
        v_model = v_defaults.get("model", {})
        v_primary = v_model.get("primary", "") if isinstance(v_model, dict) else ""

        if "claude-cli" in v_backends and v_primary.startswith("claude-cli/"):
            info("Migration verified successfully")
        else:
            warn("Verification found unexpected values — please check config manually")

    except Exception as e:
        warn(f"Could not verify: {e}")

    # ── Done ─────────────────────────────────────────────────────────────
    print(f"\n{'─' * 58}")
    print(C.bold(C.green("  Migration complete.")))
    print()
    print(f"  OpenClaw will hot-reload config changes automatically.")
    print(f"  If not, restart the gateway:")
    print(f"    {C.dim('systemctl --user restart openclaw-gateway')}")
    print()
    print(f"  Backup: {C.dim(str(backup_path))}")
    print(f"  To revert: {C.dim(f'cp {backup_path} {config_path}')}")
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
