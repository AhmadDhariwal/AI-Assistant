"""Public errors contain only server-selected codes and summaries."""

from starlette.responses import JSONResponse


class PublicError(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers

    def response(self, request_id: str) -> JSONResponse:
        return JSONResponse(
            {
                "error": {
                    "code": self.code,
                    "message": self.message,
                    "details": {},
                    "request_id": request_id,
                }
            },
            status_code=self.status,
            headers=self.headers,
        )


def unauthorized() -> PublicError:
    return PublicError(
        401,
        "UNAUTHORIZED",
        "Valid credentials are required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def chat_deleted() -> PublicError:
    return PublicError(
        404, "CONVERSATION_DELETED", "This chat was deleted. Choose or start another chat."
    )


def forbidden() -> PublicError:
    return PublicError(403, "FORBIDDEN", "This credential lacks the required scope.")


def rate_limited(seconds: int) -> PublicError:
    return PublicError(
        429, "RATE_LIMITED", "Please retry later.", headers={"Retry-After": str(seconds)}
    )
