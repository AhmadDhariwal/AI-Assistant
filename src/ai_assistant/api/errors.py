"""Public errors contain only server-selected codes and summaries."""

from starlette.responses import JSONResponse

_RETRIEVAL = {
    "RETRIEVAL_AUTH_REPLAY": (409, "Research authorization was already used."),
    "RETRIEVAL_CANCELLED": (409, "Retrieval or research was cancelled."),
    "RETRIEVAL_AUTH_EXPIRED": (410, "Research authorization has expired."),
    "RETRIEVAL_QUOTA_OR_RATE_LIMITED": (
        429,
        "Tavily free-tier rate limit or credit quota was reached.",
    ),
    "RETRIEVAL_AGGREGATE_LIMIT": (429, "Research request or byte limit was exceeded."),
    "RETRIEVAL_CREDIT_ESCALATION": (
        429,
        "Tavily credit consumption exceeded the basic single-credit bound.",
    ),
    "RETRIEVAL_QUERY_INVALID": (400, "Search or retrieval query is invalid."),
    "RETRIEVAL_FILE_TOO_LARGE": (400, "A document exceeded the size limit."),
    "RETRIEVAL_FILE_LIMIT": (400, "Too many documents matched the retrieval scope."),
    "RETRIEVAL_INVALID_TEXT": (400, "Document content is not valid UTF-8 text."),
    "RETRIEVAL_CONTENT_TOO_LARGE": (400, "Fetched webpage exceeded the safety size limit."),
    "RETRIEVAL_CONTENT_TYPE_DENIED": (400, "Fetched webpage media type is not supported."),
    "RETRIEVAL_PROVENANCE_INVALID": (400, "Source provenance verification failed."),
    "RETRIEVAL_CONTEXT_LIMIT": (400, "Retrieved context exceeded the safety limit."),
    "RETRIEVAL_DEADLINE_EXCEEDED": (503, "Retrieval or research timed out."),
    "RETRIEVAL_NETWORK_ERROR": (503, "External network retrieval failed."),
    "RETRIEVAL_PROVIDER_ERROR": (503, "Search provider returned an invalid response."),
    "RETRIEVAL_UNAVAILABLE": (503, "The requested retrieval source is unavailable."),
}


def retrieval_failure(code: str) -> tuple[int, str]:
    """The status and message of a refused or failed retrieval, for the laptop and the phone."""
    return _RETRIEVAL.get(code, (403, "Retrieval or research request was denied by policy."))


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
