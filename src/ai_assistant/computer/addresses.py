"""Web addresses. Only plain public https addresses that a person can read and compare."""

import re
from ipaddress import ip_address
from urllib.parse import quote, urlsplit

from ai_assistant.llm.privacy import contains_credential
from ai_assistant.retrieval.network import _FORBIDDEN_HOST_SUFFIXES

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
_ENDING = re.compile(r"[a-z]{2,63}", re.ASCII)
_TEXT = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.ASCII)
_EMBEDDED_IP = re.compile(r"(?:^|[.-])\d{1,3}(?:[.-]\d{1,3}){3}(?:[.-]|$)", re.ASCII)
# Nothing is looked up, so only public names that are known to lead back to this laptop are listed.
_LEADS_BACK = (
    *(".localtest.me", ".lvh.me", ".vcap.me", ".lacolhost.com"),
    *(".nip.io", ".sslip.io", ".xip.io"),
)
_LOCAL = (
    *_FORBIDDEN_HOST_SUFFIXES,
    *(".test", ".example", ".invalid", ".onion", ".corp", ".home"),
    *_LEADS_BACK,
)
_SEARCH = {
    "YouTube": "https://www.youtube.com/results?search_query=",
    "Google": "https://www.google.com/search?q=",
}


def safe_address(value: str) -> str:
    """The same address with a small-letter host, or ValueError. Nothing is looked up."""
    if not 1 <= len(value) <= 2000 or not _TEXT.fullmatch(value) or contains_credential(value):
        raise ValueError("ADDRESS_NOT_SAFE")
    if re.search(r"%(?![0-9A-Fa-f]{2})", value):
        raise ValueError("ADDRESS_NOT_SAFE")
    parts = urlsplit(value)
    if parts.scheme != "https" or "@" in parts.netloc or not parts.hostname:
        raise ValueError("ADDRESS_NOT_SAFE")
    host = parts.hostname
    # The raw text is compared, so that a port such as ":0443" or "host:" is refused too.
    if parts.netloc.lower() not in {host, f"{host}:443"} or not _public_name(host):
        raise ValueError("ADDRESS_NOT_SAFE")
    return parts._replace(netloc=host).geturl()


def _public_name(host: str) -> bool:
    labels = host.split(".")
    if (
        len(host) > 253
        or len(labels) < 2
        or not all(_LABEL.fullmatch(label) for label in labels)
        or any(label.startswith("xn--") or label[2:4] == "--" for label in labels)
        or not _ENDING.fullmatch(labels[-1])
        or f".{host}".endswith(_LOCAL)
        or _EMBEDDED_IP.search(host)
    ):
        return False
    try:
        ip_address(host)
    except ValueError:
        return True
    return False


def search_address(site: str, query: str) -> str:
    return safe_address(_SEARCH[site] + quote(query, safe=""))
