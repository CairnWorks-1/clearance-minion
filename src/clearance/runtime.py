"""Create an isolated OpenMinion configuration for Clearance.

Clearance never touches ``~/.openminion``. It runs OpenMinion's own ``setup``
command against a private home under the state directory (``.clearance/`` by
default), then applies a few runtime settings that suit slow local models.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelSettings:
    provider: str = "custom-openai-compatible"
    base_url: str | None = "http://127.0.0.1:8085/v1"
    model: str = "qwen3.5-2b"
    request_timeout: int = 300  # seconds per provider request (CPU models are slow)
    turn_timeout: int = 900  # seconds per agent turn
    max_tokens: int = 768  # cap per model call; the preset default (0) means unlimited
    temperature: float = 0.2  # OpenMinion's configured value; the shim sends it (OpenMinion does not)

    @property
    def label(self) -> str:
        where = self.base_url or "preset endpoint"
        return f"{self.provider}:{self.model} @ {where}"


def openminion_env(home: Path) -> dict[str, str]:
    env = {
        "OPENMINION_HOME": str(home),
        "OPENMINION_DATA_ROOT": str(home / ".openminion"),
    }
    # llama.cpp and Ollama ignore the key, but the preset wants the variable set.
    env.setdefault("OPENAI_COMPATIBLE_API_KEY", os.environ.get("OPENAI_COMPATIBLE_API_KEY", "local-no-key"))
    return env


def _deep_update(target: dict, patch: dict) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = value


def ensure_config(state_dir: Path, settings: ModelSettings) -> Path:
    """Write (or rewrite) the private OpenMinion config and return its path."""

    home = (state_dir / "openminion").resolve()
    home.mkdir(parents=True, exist_ok=True)
    config_path = home / ".openminion" / "agents.json"
    env = {**os.environ, **openminion_env(home)}
    cmd = [
        sys.executable,
        "-m",
        "openminion",
        "setup",
        "--no-chat",
        "--provider",
        settings.provider,
        "--model",
        settings.model,
    ]
    if settings.base_url:
        cmd += ["--base-url", settings.base_url]
    if config_path.exists():
        config_path.unlink()  # setup refuses to silently merge provider presets
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, cwd=home)
    if proc.returncode != 0 or not config_path.exists():
        raise RuntimeError(
            "openminion setup failed:\n" + (proc.stderr or proc.stdout).strip()[-2000:]
        )

    config = json.loads(config_path.read_text(encoding="utf-8"))
    agent_id = config.get("default_agent", "openminion")
    provider_key = config["agents"][agent_id].get("provider", "openai")
    _deep_update(
        config,
        {
            "providers": {
                provider_key: {
                    "timeout_seconds": settings.request_timeout,
                    # The custom preset ships max_tokens=0 (no cap). A small model
                    # that loops can then generate until the context is full.
                    "max_tokens": settings.max_tokens,
                    "temperature": settings.temperature,
                }
            },
            "runtime": {
                # Clearance keeps its own records (cache + receipts); agent memory
                # would only add an extra model call per turn.
                "memory_enabled": False,
                "chat_turn_timeout_seconds": float(settings.turn_timeout),
                "brain_turn_timeout_seconds": settings.turn_timeout,
            },
            "gateway": {"api_turn_timeout_seconds": settings.turn_timeout},
        },
    )
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path


def activate(state_dir: Path) -> None:
    """Point this process's OpenMinion runtime at the private home."""

    os.environ.update(openminion_env((state_dir / "openminion").resolve()))
