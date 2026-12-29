"""Fixed identities and limits. None of them can be changed by a setting or an argument."""

import struct
from hashlib import sha1

SERVICE_NAME = "AIAssistantRemoteGateway"
GATEWAY_PORT = 8444
CORE_PORT = 8000
PERIOD_SECONDS = 12 * 60 * 60

# The one address the phone may use. Passkeys belong to this name, so changing it unpairs the phone.
PHONE_HOST = "studio.tail7a1eab.ts.net"
PHONE_ORIGIN = f"https://{PHONE_HOST}"
IDLE_SECONDS = 30 * 60
CODE_SECONDS = 60

# Stage 5 enables pairing, sign-in and a synthetic test stream (Stage 2), and 46 of the 66 laptop
# operations: the 11 of Stage 3 (ten GET requests and activating Emergency Stop), the 7 chat
# operations of Stage 4 and the 28 of Stage 5 (tasks, approvals, coding, research and plans). The
# other 20 are laptop only. Raising this number is a reviewed code change.
# The ordinary Studio stays at Stage 4: see ``STAGE_5_LOCKED`` in controller.py.
ENABLED_STAGE = 5
# Fixes from the plan that are finished. An operation that needs another one stays denied.
DONE_FIXES = frozenset({"C1", "C2", "C3", "C4"})

MAX_BODY = 32 * 1024
MAX_HEADERS = 8 * 1024
MAX_CONNECTIONS = 16
STOP_CONNECTIONS = 4
MAX_STREAMS = 2
READS_PER_MINUTE = 60
WRITES_PER_MINUTE = 10
STOPS_PER_MINUTE = 10
FILES_PER_MINUTE = 120

BEAT_SECONDS = 0.5
STALE_SECONDS = 2.5
SILENT_SECONDS = 5.0
HOLD_PORT_SECONDS = 30.0


def service_sid(name: str) -> str:
    """Windows derives a service's SID from its upper-case name, so no lookup is needed."""
    digest = sha1(name.upper().encode("utf-16-le"), usedforsecurity=False).digest()
    return "S-1-5-80-" + "-".join(str(part) for part in struct.unpack("<5I", digest))


SERVICE_SID = service_sid(SERVICE_NAME)
