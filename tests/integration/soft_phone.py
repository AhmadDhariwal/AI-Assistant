"""A phone made of software. Every result with it is SIMULATED, never a real-phone result."""

import json
from hashlib import sha256
from secrets import token_bytes

from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from remote_fixture import Rig

from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.webauthn import encode, signed_text

ES256 = ec.ECDSA(SHA256())


def point(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


class SoftPhone:
    def __init__(self, item: Rig) -> None:
        self.item = item
        self.device_key = ec.generate_private_key(ec.SECP256R1())
        self.passkey = ec.generate_private_key(ec.SECP256R1())
        self.credential = token_bytes(20)
        self.counter = 0
        self.uses = 0
        self.session = self.binding = ""
        self.pairing = self.number = ""

    # What a browser would do. Each argument can be made wrong.

    def client_data(self, kind: str, challenge: str, /, **changes: object) -> str:
        data = {"type": kind, "challenge": challenge, "origin": PHONE_ORIGIN, "crossOrigin": False}
        return encode(json.dumps({**data, **changes}).encode())

    def authenticator(self, *, rp: str = PHONE_HOST, flags: int = 0x05, new: bool = False) -> bytes:
        data = sha256(rp.encode()).digest() + bytes([flags | 0x40 * new])
        data += self.uses.to_bytes(4, "big")
        if new:
            public = point(self.passkey)
            cose = bytes.fromhex("a5010203262001215820") + public[1:33]
            cose += bytes.fromhex("225820") + public[33:]
            data += bytes(16) + len(self.credential).to_bytes(2, "big") + self.credential + cose
        return data

    def signed(
        self,
        operation: str,
        body: dict[str, object] | None,
        *,
        binding: str | None = None,
        params: dict[str, object] | None = None,
        idempotency_key: str | None = None,
        counter: int | None = None,
        key: ec.EllipticCurvePrivateKey | None = None,
    ) -> dict[str, str]:
        if counter is None:
            self.counter += 1
            counter = self.counter
        nonce = encode(token_bytes(16))
        binding = self.binding if binding is None else binding
        text = signed_text(operation, params or {}, body, idempotency_key, binding, nonce, counter)
        r, s = utils.decode_dss_signature((key or self.device_key).sign(text, ES256))
        headers = {
            "X-Studio-Counter": str(counter),
            "X-Studio-Nonce": nonce,
            "X-Studio-Signature": encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")),
        }
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def signed_in(self) -> dict[str, str]:
        if not self.session:
            return {}
        return {
            "Cookie": f"__Host-studio-remote={self.session}",
            "X-Studio-Binding": self.binding,
        }

    async def send(self, operation: str, body=None, *, params=None, **headers: str):
        return await self.item.http(
            "POST", f"/v1/op/{operation}", {"params": params or {}, "body": body}, **headers
        )

    # Complete steps.

    async def start(self, code: str):
        body = {"code": code, "device_key": encode(point(self.device_key))}
        return await self.send("remote.pair_start", body)

    def finish_body(self, challenge: str, **changes: object) -> dict[str, object]:
        return {
            "pairing": self.pairing,
            "client_data": self.client_data("webauthn.create", challenge),
            "authenticator_data": encode(self.authenticator(new=True)),
            **changes,
        }

    async def finish(self, body: dict[str, object], **headers: str):
        if not headers:
            headers = self.signed("remote.pair_finish", body, binding="")
        return await self.send("remote.pair_finish", body, **headers)

    async def present(self) -> str:
        """Up to the matching number."""
        url, _ = await self.item.controller.start_pairing()
        status, reply = await self.start(url.partition("#pair=")[2])
        assert status == 200, reply
        self.pairing = reply["pairing"]
        status, reply = await self.finish(self.finish_body(reply["challenge"]))
        assert status == 200, reply
        self.number = reply["number"]
        return self.number

    async def pair(self) -> None:
        await self.item.controller.decide_pairing(await self.present(), True)

    async def challenge(self) -> str:
        status, reply = await self.send("remote.sign_in_start", {})
        assert status == 200, reply
        return reply["challenge"]

    def sign_in_body(self, challenge: str, **changes: object) -> dict[str, object]:
        """``client``, ``rp``, ``flags`` and ``passkey`` change what is signed."""
        self.uses += 1
        client = self.client_data("webauthn.get", challenge, **changes.pop("client", {}))
        data = self.authenticator(
            rp=changes.pop("rp", PHONE_HOST), flags=changes.pop("flags", 0x05)
        )
        from ai_assistant.remote.webauthn import decode

        signer = changes.pop("passkey", self.passkey)
        signature = signer.sign(data + sha256(decode(client)).digest(), ES256)
        return {
            "credential": encode(self.credential),
            "client_data": client,
            "authenticator_data": encode(data),
            "signature": encode(signature),
            **changes,
        }

    async def sign_in(self):
        body = self.sign_in_body(await self.challenge())
        reply = await self.send(
            "remote.sign_in", body, **self.signed("remote.sign_in", body, binding="")
        )
        if reply[0] == 200:
            cookie = self.item.set_cookie
            self.session = cookie.partition("=")[2].partition(";")[0]
            self.binding = reply[1]["binding"]
        return reply

    async def act(
        self,
        operation: str,
        body=None,
        *,
        params: dict[str, object] | None = None,
        idempotency_key: str | None = None,
        confirmation: str | None = None,
    ):
        headers = self.signed_in() | self.signed(
            operation, body, params=params, idempotency_key=idempotency_key
        )
        if confirmation is not None:
            headers["X-Studio-Confirmation"] = confirmation
        return await self.send(operation, body, params=params, **headers)

    async def emergency_stop(self, body: dict[str, object] | None = None):
        payload = {"action": "activate"} if body is None else body
        headers = self.signed("system.stop", {"action": "activate"}, binding="")
        return await self.item.http("POST", "/v1/emergency-stop", payload, **headers)

    async def confirm(
        self,
        operation: str,
        params: dict[str, object],
        body: dict[str, object] | None,
        **assertion_changes: object,
    ) -> tuple[int, dict[str, object]]:
        status, reply = await self.act(
            "remote.confirm_start", {"operation": operation, "params": params, "body": body}
        )
        if status != 200:
            return status, reply
        proof = self.sign_in_body(reply["challenge"], **assertion_changes)
        return await self.act("remote.confirm", proof)

    async def read(self, operation: str = "remote.session", **params: object):
        return await self.send(operation, params=params, **self.signed_in())
