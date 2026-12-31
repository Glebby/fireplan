"""IBKR Flex Web Service (version 3): fetch an Activity Flex Query statement with a token and
a query ID (issue #13, ADR 0008).

1. `SendRequest?t=<token>&q=<query id>&v=3` answers a reference code and a URL.
2. `<url>?q=<reference code>&t=<token>&v=3` answers the statement once it's generated, and a
   `FlexStatementResponse` with error 1019 until then.

The token travels in the query string, so URLs are never logged; errors carry safe messages.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import anyio
import defusedxml.ElementTree as defused
import httpx
from defusedxml import DefusedXmlException
from fireplan.portfolio.importing import MAX_BYTES
from fireplan.security.crypto import DecryptionError, SecretBox

SEND_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest"
TIMEOUT = httpx.Timeout(30.0)
TEST_TIMEOUT = httpx.Timeout(10.0)  # "Test" in the app: someone is waiting
_RESPONSE = "FlexStatementResponse"
_IBKR_HOST = "interactivebrokers.com"

# A token may make about 10 requests a minute (error 1018 beyond), and a statement usually takes
# a few seconds to a minute to generate.
SEND_RETRY_DELAYS: tuple[float, ...] = (10, 30)
POLL_DELAYS: tuple[float, ...] = (3, 7, 7, 10, 10, 15, 15, 20, 30, 30, 30, 30)

IN_PROGRESS = 1019
# Worth asking again shortly (statement not ready, server busy, rate limit).
RETRYABLE = frozenset({1001, 1004, 1005, 1006, 1007, 1008, 1009, 1018, 1019, 1021})

MESSAGES: dict[int, str] = {
    1001: "IBKR couldn't generate the statement at this time; try again later.",
    1003: "IBKR says the statement isn't available.",
    1004: "IBKR says the statement is incomplete at this time; try again later.",
    1005: "IBKR's settlement data isn't ready yet; try again later.",
    1006: "IBKR's FIFO P/L data isn't ready yet; try again later.",
    1007: "IBKR's MTM P/L data isn't ready yet; try again later.",
    1008: "IBKR's P/L data isn't ready yet; try again later.",
    1009: "IBKR's server is under heavy load; try again later.",
    1010: "IBKR no longer supports legacy Flex Queries: create an Activity Flex Query.",
    1011: "IBKR says the service account is inactive.",
    1012: "The Flex token has expired: generate a new one in IBKR and save it here.",
    1013: "IBKR refused this server's IP address: check the token's IP restriction.",
    1014: "IBKR says the query ID is invalid: check it in the list of Flex Queries.",
    1015: "IBKR says the Flex token is invalid: check it, or generate a new one.",
    1016: "IBKR says the account is invalid.",
    1017: "IBKR says the reference code is invalid; try again.",
    1018: "Too many requests to IBKR with this token; try again in a few minutes.",
    1019: "IBKR is still generating the statement; try again in a few minutes.",
    1020: "IBKR couldn't validate the request: check the token and query ID.",
    1021: "IBKR couldn't return the statement at this time; try again later.",
}


async def _sleep(seconds: float) -> None:
    await anyio.sleep(seconds)  # looked up at call time, so tests can skip the waits


class FlexError(Exception):
    """The statement couldn't be fetched. The message is safe to show and store."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Reference:
    code: str
    url: str


@dataclass(frozen=True)
class Credentials:
    token: str = field(repr=False)
    query_id: str

    def seal(self, box: SecretBox) -> str:
        return box.encrypt(json.dumps({"token": self.token, "query_id": self.query_id}))

    @classmethod
    def unseal(cls, box: SecretBox, sealed: str) -> Credentials:
        try:
            data = json.loads(box.decrypt(sealed))
            return cls(token=str(data["token"]), query_id=str(data["query_id"]))
        except (DecryptionError, ValueError, KeyError, TypeError) as exc:
            # e.g. FIREPLAN_SECRET_KEY changed since they were saved
            raise FlexError("The saved Flex credentials can't be read: save them again.") from exc


def _refusal(root: ET.Element) -> FlexError:
    text = (root.findtext("ErrorCode") or "").strip()
    code = int(text) if text.isdigit() else None
    message = MESSAGES.get(code or 0) or (
        f"IBKR refused the request (error {code})." if code else "IBKR refused the request."
    )
    return FlexError(message, code=code)


def _xml(body: bytes) -> ET.Element | None:
    try:
        root: ET.Element = defused.fromstring(body, forbid_dtd=True)
    except (ET.ParseError, DefusedXmlException):
        return None
    return root


async def _get(
    http: httpx.AsyncClient,
    url: str,
    params: dict[str, str],
    http_timeout: httpx.Timeout = TIMEOUT,
) -> bytes:
    """The answer's body, read up to MAX_BYTES (the same limit as an uploaded file). httpx's
    errors carry the URL, with the token, so none escapes."""
    try:
        async with http.stream("GET", url, params=params, timeout=http_timeout) as response:
            if response.status_code != 200:
                raise FlexError(f"IBKR's Flex Web Service answered HTTP {response.status_code}.")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise FlexError(
                        f"IBKR's statement is larger than {MAX_BYTES // (1024 * 1024)} MB: "
                        "shorten the Flex Query's period."
                    )
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as exc:
        raise FlexError("Couldn't reach IBKR's Flex Web Service; try again later.") from exc
    return bytes(body)


def _statement_url(url: str) -> str:
    """The GetStatement URL from IBKR's answer, only on an IBKR host: the token is sent to it."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host == _IBKR_HOST or host.endswith("." + _IBKR_HOST)):
        raise FlexError("IBKR answered with an unexpected statement address.")
    return url


async def send_request(
    http: httpx.AsyncClient,
    *,
    token: str,
    query_id: str,
    retry_delays: Sequence[float] = SEND_RETRY_DELAYS,
    http_timeout: httpx.Timeout = TIMEOUT,
) -> Reference:
    """Asks IBKR to generate the query's statement."""
    params = {"t": token, "q": query_id, "v": "3"}
    for attempt in range(len(retry_delays) + 1):
        root = _xml(await _get(http, SEND_URL, params, http_timeout))
        if root is None or root.tag != _RESPONSE:
            raise FlexError("IBKR's Flex Web Service gave an answer fireplan can't read.")
        if (root.findtext("Status") or "").strip() == "Success":
            code = (root.findtext("ReferenceCode") or "").strip()
            url = (root.findtext("Url") or "").strip()
            if not code or not url:
                raise FlexError("IBKR's answer has no reference code.")
            return Reference(code, _statement_url(url))
        error = _refusal(root)
        if error.code not in RETRYABLE or attempt == len(retry_delays):
            raise error
        await _sleep(retry_delays[attempt])
    raise AssertionError("unreachable")


async def get_statement(
    http: httpx.AsyncClient,
    reference: Reference,
    *,
    token: str,
    delays: Sequence[float] = POLL_DELAYS,
) -> bytes:
    """Polls until the statement is generated; returns its XML."""
    params = {"q": reference.code, "t": token, "v": "3"}
    for attempt in range(len(delays) + 1):
        if attempt:
            await _sleep(delays[attempt - 1])
        body = await _get(http, reference.url, params)
        root = _xml(body)
        if root is None or root.tag != _RESPONSE:
            return body  # the statement (the import parser checks it)
        error = _refusal(root)
        if error.code not in RETRYABLE:
            raise error
    raise FlexError(MESSAGES[IN_PROGRESS], code=IN_PROGRESS)


async def fetch_statement(http: httpx.AsyncClient, *, token: str, query_id: str) -> bytes:
    """The query's current statement (Flex Query XML)."""
    reference = await send_request(http, token=token, query_id=query_id)
    await _sleep(POLL_DELAYS[0])
    return await get_statement(http, reference, token=token)
