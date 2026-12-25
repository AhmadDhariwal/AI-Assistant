"""Laptop-only controls. The phone has no operation for them."""

from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel, ConfigDict

from ai_assistant.api.auth import Principal
from ai_assistant.api.errors import PublicError, forbidden
from ai_assistant.remote.controller import RemoteController, RemoteUnavailable, Status


class RemotePower(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    on: bool


class RemoteView(BaseModel):
    state: Literal["not_installed", "off", "starting", "on", "stopping", "unavailable"]
    seconds_left: int
    ends_at: datetime | None
    published: bool
    warning: str | None


_ABSENT = Status("not_installed", 0, None, False, None)


def install_remote(app: FastAPI, controller: RemoteController | None) -> None:
    def principal(request: Request) -> Principal:
        return cast(Principal, request.state.principal)

    async def view() -> RemoteView:
        status = _ABSENT if controller is None else await controller.status()
        return RemoteView(
            state=status.state,
            seconds_left=status.seconds_left,
            ends_at=status.ends_at,
            published=status.published,
            warning=status.warning,
        )

    @app.get("/api/v1/remote")
    async def remote_status(owner: Annotated[Principal, Depends(principal)]) -> RemoteView:
        return await view()

    @app.post("/api/v1/remote/power")
    async def remote_power(
        owner: Annotated[Principal, Depends(principal)], body: RemotePower
    ) -> RemoteView:
        if owner.channel != "browser":
            raise forbidden()
        if controller is None:
            raise PublicError(409, "REMOTE_NOT_INSTALLED", "Remote access is not installed.")
        try:
            await (controller.turn_on() if body.on else controller.turn_off())
        except RemoteUnavailable as error:
            code = (
                "REMOTE_NOT_INSTALLED"
                if error.code == "REMOTE_NOT_INSTALLED"
                else "REMOTE_UNAVAILABLE"
            )
            raise PublicError(409, code, "Remote access could not be turned on.") from None
        return await view()
