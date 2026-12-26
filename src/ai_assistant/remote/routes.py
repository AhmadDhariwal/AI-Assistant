"""Laptop-only controls. The phone has no operation for them."""

from datetime import UTC, datetime
from typing import Annotated, Literal, cast

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel, ConfigDict, Field

from ai_assistant.api.auth import Principal
from ai_assistant.api.errors import PublicError, forbidden
from ai_assistant.remote.constants import PHONE_ORIGIN
from ai_assistant.remote.controller import RemoteController, RemoteUnavailable, Status
from ai_assistant.remote.phones import PairingRefused, PhoneStoreError


class RemotePower(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    on: bool


class Nothing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PairingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    number: str = Field(pattern=r"^[0-9]{6}$")  # What the owner saw on this screen.
    accept: bool


class PhoneDetails(BaseModel):
    paired_at: datetime
    signed_in_at: datetime | None
    signed_in: bool
    streams: int


class PairingDetails(BaseModel):
    stage: Literal["code", "creating", "compare", "paired", "refused"]
    seconds_left: int
    number: str | None


class PairingCode(BaseModel):
    url: str = Field(repr=False)
    seconds_left: int


class RemoteView(BaseModel):
    state: Literal["not_installed", "off", "starting", "on", "stopping", "unavailable"]
    seconds_left: int
    ends_at: datetime | None
    published: bool
    warning: str | None
    address: str
    phone: PhoneDetails | None
    pairing: PairingDetails | None


_ABSENT = Status("not_installed", 0, None, False, None)
_REFUSALS = {
    "PHONE_ALREADY_PAIRED": "A phone is already paired. Remove it first.",
    "REMOTE_OFF": "Turn remote access on first.",
    "NO_PAIRING_WAITING": "No phone is waiting. Start again with a new code.",
    "NUMBER_MISMATCH": "The number was not right. The phone was not paired.",
}


def _time(value: float | None) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(value, UTC)


def install_remote(app: FastAPI, controller: RemoteController | None) -> None:
    def principal(request: Request) -> Principal:
        return cast(Principal, request.state.principal)

    def owner_at_laptop(request: Request) -> RemoteController:
        """A signed-in Studio page. The command-line token cannot use these controls."""
        if principal(request).channel != "browser":
            raise forbidden()
        if controller is None:
            raise PublicError(409, "REMOTE_NOT_INSTALLED", "Remote access is not installed.")
        return controller

    async def view() -> RemoteView:
        status = _ABSENT if controller is None else await controller.status()
        phone, pairing = status.phone, status.pairing
        return RemoteView(
            state=status.state,
            seconds_left=status.seconds_left,
            ends_at=status.ends_at,
            published=status.published,
            warning=status.warning,
            address=PHONE_ORIGIN,
            phone=None
            if phone is None
            else PhoneDetails(
                paired_at=datetime.fromtimestamp(phone.paired_at, UTC),
                signed_in_at=_time(phone.signed_in_at),
                signed_in=phone.signed_in,
                streams=status.streams,
            ),
            pairing=None
            if pairing is None
            else PairingDetails(
                stage=pairing.stage, seconds_left=pairing.seconds_left, number=pairing.number
            ),
        )

    def refused(error: Exception) -> PublicError:
        if isinstance(error, PairingRefused):
            code = str(error)
            return PublicError(409, code, _REFUSALS[code])
        return PublicError(503, "PHONE_STORE_UNAVAILABLE", "The phone file cannot be used.")

    @app.get("/api/v1/remote")
    async def remote_status(owner: Annotated[Principal, Depends(principal)]) -> RemoteView:
        return await view()

    @app.post("/api/v1/remote/power")
    async def remote_power(
        remote: Annotated[RemoteController, Depends(owner_at_laptop)], body: RemotePower
    ) -> RemoteView:
        try:
            await (remote.turn_on() if body.on else remote.turn_off())
        except RemoteUnavailable as error:
            code = (
                "REMOTE_NOT_INSTALLED"
                if error.code == "REMOTE_NOT_INSTALLED"
                else "REMOTE_UNAVAILABLE"
            )
            raise PublicError(409, code, "Remote access could not be turned on.") from None
        return await view()

    @app.post("/api/v1/remote/pairing")
    async def remote_pairing(
        remote: Annotated[RemoteController, Depends(owner_at_laptop)], body: Nothing
    ) -> PairingCode:
        try:
            url, seconds = await remote.start_pairing()
        except (PairingRefused, PhoneStoreError) as error:
            raise refused(error) from None
        return PairingCode(url=url, seconds_left=seconds)

    @app.post("/api/v1/remote/pairing/decision")
    async def remote_pairing_decision(
        remote: Annotated[RemoteController, Depends(owner_at_laptop)], body: PairingDecision
    ) -> RemoteView:
        try:
            await remote.decide_pairing(body.number, body.accept)
        except (PairingRefused, PhoneStoreError) as error:
            raise refused(error) from None
        return await view()

    @app.post("/api/v1/remote/phone/revoke")
    async def remote_revoke(
        remote: Annotated[RemoteController, Depends(owner_at_laptop)], body: Nothing
    ) -> RemoteView:
        try:
            await remote.revoke_phone()
        except PhoneStoreError as error:
            raise refused(error) from None
        return await view()
