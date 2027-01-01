"""Web addresses. Only plain public https addresses that a person can read and compare.

And the one link to a chat in the WhatsApp app.
"""

import re
from ipaddress import ip_address
from urllib.parse import quote, unquote, urlsplit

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
TEXT = "{text}"  # The one place for the encoded search text.
# A plus sign, the country code and the number: 8 to 15 digits, without spaces.
NUMBER = r"^\+[1-9][0-9]{7,14}$"
_LINK_LIMIT = 2000
# Only for a website line without its own search address, as in an older settings file.
DEFAULT_SEARCH = {
    "YouTube": f"https://www.youtube.com/results?search_query={TEXT}",
    "Google": f"https://www.google.com/search?q={TEXT}",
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


def search_address(search: str, query: str) -> str:
    """The address for one search. ``search`` is a checked template or the name of a default."""
    template = DEFAULT_SEARCH.get(search, search)
    address = safe_address(template.replace(TEXT, quote(query, safe="")))
    # A browser removes "." and "..", so such a text would lead to another page.
    if any(unquote(part) in {".", ".."} for part in urlsplit(address).path.split("/")):
        raise ValueError("ADDRESS_NOT_SAFE")
    return address


def chat_link(number: str, text: str) -> str:
    """The chat with this number and this text in its box. Opening it sends nothing."""
    if not text or not re.fullmatch(NUMBER.strip("^$"), number, re.ASCII):
        raise ValueError("LINK_NOT_SAFE")
    # Every character except letters, digits and "-._~" is encoded, so no second value can begin.
    link = f"whatsapp://send?phone={number[1:]}&text={quote(text, safe='')}"
    if len(link) > _LINK_LIMIT:
        raise ValueError("LINK_NOT_SAFE")
    return link


def default_search(name: str, url: str) -> str | None:
    """The usual search of YouTube or Google, on the host that the owner wrote."""
    host = urlsplit(safe_address(url)).netloc
    for known, template in DEFAULT_SEARCH.items():
        start = host.removeprefix("www.").removeprefix("m.")
        if known.casefold() == name.casefold() and start.startswith(f"{known.casefold()}."):
            return template.replace(urlsplit(template).netloc, host, 1)
    return None


def search_template(value: str, url: str) -> str:
    """A safe https address on the host of ``url`` with one place, after the host, or ValueError."""
    start = urlsplit(value.partition(TEXT)[0])
    if value.count(TEXT) != 1 or not (start.path or start.query):
        raise ValueError("SEARCH_NOT_SAFE")
    if urlsplit(search_address(value, "x")).hostname != urlsplit(url).hostname:
        raise ValueError("SEARCH_NOT_SAFE")
    return value
