"""Fixed, supervised probe agent. No route accepts a desktop operation."""

import asyncio
import os
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from ai_assistant.desktop.ipc import WindowsPipe
from ai_assistant.desktop.protocol import BytePipe, IPCError, authenticate, decode
from ai_assistant.desktop.session import WindowsIdentity, validate_pair
from ai_assistant.desktop.supervisor import Bootstrap, entry_digest


async def run_agent(
    pipe: BytePipe, secret: bytes, binding: bytes, recheck: Callable[[], None]
) -> None:
    channel = await authenticate(
        pipe, role="agent", secret=secret, binding=binding, recheck_peer=recheck
    )
    try:
        if await channel.receive() != "probe":
            raise IPCError("Unexpected agent request.")
        recheck()
        await channel.send("ready")
        if await channel.receive() != "shutdown":
            raise IPCError("Unexpected agent request.")
        await channel.send("closed")
    finally:
        channel.close()


def main() -> int:
    if os.name != "nt" or len(sys.argv) != 1 or sys.stdin.isatty():
        return 1
    try:
        with ExitStack() as stack:
            raw = sys.stdin.buffer.read(1025)
            sys.stdin.close()
            if len(raw) > 1024:
                return 1
            bootstrap = decode(Bootstrap, raw)
            entry = entry_digest(Path(__file__))
            if entry != bootstrap.entry_digest:
                raise IPCError("Installed agent entry point changed.")
            native = WindowsIdentity()
            own = native.pin(os.getpid())
            stack.callback(own.close)
            agent = own.identity()
            core = native.pin(bootstrap.core.pid)
            stack.callback(core.close)
            pipe = WindowsPipe.client(bootstrap.name)
            stack.callback(pipe.close)

            def recheck() -> None:
                if (
                    pipe.peer_pid(server=False) != bootstrap.core.pid
                    or core.identity() != bootstrap.core
                    or own.identity() != agent
                ):
                    raise IPCError("Pipe peer was replaced.")
                native.require_console(agent.session)

            binding = validate_pair(bootstrap.core, agent) + entry.encode("ascii")
            asyncio.run(run_agent(pipe, bytes.fromhex(bootstrap.secret_hex), binding, recheck))
    except (IPCError, OSError, TimeoutError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
