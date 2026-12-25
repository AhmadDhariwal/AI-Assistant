"""Canonical browser-only account endpoints, guarded by Transport."""

from secrets import token_urlsafe
from threading import Lock

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from ai_assistant.api.accounts import COOKIE, DAY
from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError, forbidden, unauthorized


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    password: SecretStr = Field(min_length=15, max_length=256)
    remember: bool = False


class Setup(Login):
    code: SecretStr = Field(min_length=22, max_length=22)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    current: SecretStr = Field(max_length=256)
    password: SecretStr = Field(min_length=15, max_length=256)


class Removal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device: int | None = Field(gt=0, le=2**53 - 1)


def install_accounts(app: FastAPI, auth: OwnerAuth) -> None:
    vault = auth.vault
    passwords = Lock()

    def current(request: Request) -> int:
        principal: Principal = request.state.principal
        if principal.epoch >= 0 or not auth.active(principal):
            raise unauthorized()
        return -principal.epoch

    def issue(body: Login, response: Response) -> dict[str, object]:
        csrf = token_urlsafe(32)
        token, expiry = vault.issue(csrf, body.remember)
        response.set_cookie(
            COOKIE,
            token,
            max_age=7 * DAY if body.remember else None,
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return {"csrf": csrf, "expires": expiry}

    @app.post("/api/v1/account/login")
    def login(body: Login, response: Response) -> dict[str, object]:
        with passwords, vault.lock:
            vault.verify(body.password.get_secret_value())
            return issue(body, response)

    @app.post("/api/v1/account/enroll")
    @app.post("/api/v1/account/recover")
    def setup(body: Setup, request: Request, response: Response) -> dict[str, object]:
        with passwords, vault.lock:
            try:
                auth.consume_code(body.code.get_secret_value())
            except PublicError:
                vault.audit("pair_denied")
                raise
            action = request.url.path.rsplit("/", 1)[1]
            exists = vault.db.execute("SELECT 1 FROM owner").fetchone() is not None
            if exists != (action == "recover"):
                vault.audit("setup_denied")
                raise forbidden()
            vault.replace(body.password.get_secret_value(), action)
            auth.invalidate()
            return issue(body, response)

    @app.post("/api/v1/account/activity")
    def activity(request: Request) -> dict[str, bool]:
        current(request)
        return {"ok": True}

    @app.get("/api/v1/account/devices")
    def devices(request: Request) -> list[dict[str, object]]:
        return vault.devices(current(request))

    @app.post("/api/v1/account/revoke")
    def revoke(request: Request, body: Removal) -> dict[str, bool]:
        with vault.lock:
            current(request)
            vault.revoke(body.device)
            if body.device is None:
                auth.invalidate()
        return {"ok": True}

    @app.post("/api/v1/account/password")
    def change(request: Request, body: Change) -> dict[str, bool]:
        with passwords, vault.lock:
            current(request)
            try:
                vault.verify(body.current.get_secret_value())
            except PublicError as error:
                if error.status == 401:
                    raise forbidden() from None
                raise
            vault.replace(body.password.get_secret_value(), "change")
            auth.invalidate()
        return {"ok": True}
