"""Service entry point. It accepts no options and reads no environment variables."""

import sys

from ai_assistant.gateway.runner import Gateway, installed_owner
from ai_assistant.gateway.service import serve


def main() -> int:
    if len(sys.argv) != 1:
        return 2
    return serve(lambda: Gateway(installed_owner()))


if __name__ == "__main__":
    raise SystemExit(main())
