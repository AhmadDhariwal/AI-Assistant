"""Run the loopback listener or request a one-use pairing code locally."""

import argparse
import json
from http.client import HTTPConnection

import uvicorn

from ai_assistant.api.app import create_app
from ai_assistant.bootstrap import bootstrap
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database


def _pair(settings: Settings) -> int:
    connection = HTTPConnection(settings.app_host, settings.app_port, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/v1/auth/pairings",
            body="{}",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.local_api_token.get_secret_value()}",
            },
        )
        response = connection.getresponse()
        if response.status != 201:
            print("Pairing request was rejected.")
            return 1
        result = json.loads(response.read(4096))
        print(result["code"])
        return 0
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Local assistant HTTP and browser pairing")
    parser.add_argument("action", choices=["serve", "pair"])
    action = parser.parse_args().action
    try:
        with bootstrap() as settings:
            if action == "pair":
                return _pair(settings)
            with Database.for_settings(settings) as database:
                server = uvicorn.Server(
                    uvicorn.Config(
                        create_app(settings, database),
                        host=settings.app_host,
                        port=settings.app_port,
                        workers=1,
                        access_log=False,
                        log_level="warning",
                        proxy_headers=False,
                        server_header=False,
                        ws="none",
                        limit_concurrency=32,
                    )
                )
                server.run()
                return 0 if server.started else 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("Local assistant HTTP operation failed.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
