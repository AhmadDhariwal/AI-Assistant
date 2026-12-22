"""CLI runner for live AGENT-ISO-02 Codex WFP network & registryRead verification."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from ai_assistant.coding.codex_sandbox import run_codex_agent_iso_02_qualification


async def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="codex-iso02-", ignore_cleanup_errors=True) as td:
        result = await run_codex_agent_iso_02_qualification(
            repo_root=repo_root,
            workspace_parent=Path(td),
            broker_port=49871,
        )
    print(result.model_dump_json(indent=2))
    return 0 if result.iso_02_verified else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
