"""Source register and the single door for outgoing HTTP: every request goes through fetch()."""

import hashlib
import logging
import os
import re
import sqlite3
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

from signal380 import db

REGISTER = Path(__file__).resolve().parents[2] / "config" / "sources.yaml"
RAW_DIR = REGISTER.parents[1] / "data" / "raw"
TIMEOUT_S = 20.0
logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO line holds the whole address
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 3


class SourceError(Exception):
    """The request was refused before anything left the machine."""


class FetchError(SourceError):
    """A request was made and failed or was cut off; the failure is in fetch_log."""


class SeriesSpec(BaseModel):
    field: str
    unit: str
    fill_only: bool = False  # a stand-in: only for periods no other source has given


class Source(BaseModel):
    id: str
    name: str = ""
    base_url: str
    allowed_hosts: list[str]
    refresh_min: int
    terms_status: str
    format: str = "json"
    kind: str = "market"
    params: dict[str, str | int] = {}  # sent when the caller asks for no period
    language: str = "en"
    auth_env: str | None = None  # name of the key in .env
    auth_param: str | None = None  # query parameter that carries it
    series: dict[str, SeriesSpec] = {}
    quality_field: str | None = None
    provisional: bool | None = None  # fixed for the source; else by quality field or month
    paths: str | None = None  # pattern of the sub-paths that may be asked for
    timeout_s: float = TIMEOUT_S
    max_bytes: int = MAX_BYTES
    simulated_until: str | None = None  # UTC; earlier rows are stored is_simulated = 1


class Raw(BaseModel):
    source_id: str
    url: str
    body: bytes
    fetched_at: str
    status: int
    fetch_id: str = ""
    file_path: str = ""
    fingerprint: str = ""
    unchanged: bool = False  # same body as the source's previous good fetch


PREVIOUS = """SELECT fingerprint FROM fetch_log WHERE source_id = ?
AND status IN ('ok', 'unchanged') ORDER BY fetched_at DESC, rowid DESC LIMIT 1"""


def load_register(path: Path = REGISTER) -> dict[str, Source]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {s["id"]: Source.model_validate(s) for s in data["sources"]}


def _refusal(source: Source, url: str) -> str | None:
    """Why this address may not be requested, or None. Used for the first URL and every redirect."""
    parts = urlparse(url)
    if parts.scheme != "https":
        return f"https only: {parts.scheme}://{parts.hostname}"  # a query may hold a key
    if parts.hostname not in source.allowed_hosts:
        return f"host not allowed: {parts.hostname}"
    return None


def _clean(
    url: httpx.URL, source: Source, secret: str, status: int, body: bytes
) -> tuple[str, int, bytes]:
    """The key is taken out of the address, and out of the body should the server echo it."""
    if secret:
        url = url.copy_remove_param(str(source.auth_param))
        body = body.replace(secret.encode(), b"[removed]")
    return str(url), status, body


def _key(source: Source) -> str:
    load_dotenv()
    return os.environ.get(source.auth_env or "", "").strip()


def is_set_up(source: Source) -> bool:
    """False if the source needs a key that the user has not given."""
    return not source.auth_env or bool(_key(source))


def _at(source: Source, path: str) -> Source:
    """The source with its address extended by a path the register allows."""
    if not path:
        return source
    if not source.paths or not re.fullmatch(source.paths, path):
        raise SourceError(f"path not allowed for {source.id}")
    return source.model_copy(update={"base_url": f"{source.base_url}/{path}"})


def _secret(source: Source) -> str:
    if not source.auth_env:
        return ""
    value = _key(source)
    if not value or not source.auth_param:
        raise SourceError(f"{source.auth_env} is empty: fill it in .env")
    return value


def _read(
    http: httpx.Client,
    source: Source,
    params: dict[str, str | int] | None,
    max_bytes: int,
    secret: str,
) -> tuple[str, int, bytes]:
    """GET with redirects re-checked against the register and the body capped while reading."""
    url = source.base_url
    if secret:
        params = {**(params or {}), str(source.auth_param): secret}
    for _ in range(MAX_REDIRECTS + 1):
        with http.stream("GET", url, params=params) as resp:
            if resp.is_redirect:
                url, params = str(resp.url.join(resp.headers["location"])), None
                if why := _refusal(source, url):
                    raise FetchError(f"redirect refused: {why}")
                continue
            body = bytearray()
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise FetchError("body over the size cap")
            return _clean(resp.url, source, secret, resp.status_code, bytes(body))
    raise FetchError("too many redirects")


def _get(
    client: httpx.Client | None,
    source: Source,
    params: dict[str, str | int] | None,
    max_bytes: int,
    secret: str,
) -> tuple[str, int, bytes]:
    """Read with the caller's client, or with a client opened and closed here."""
    if client is not None:
        return _read(client, source, params, max_bytes, secret)
    with httpx.Client(timeout=source.timeout_s, follow_redirects=False) as http:
        return _read(http, source, params, max_bytes, secret)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(conn: sqlite3.Connection, source_id: str, fetched_at: str, error: str | None,
         seconds: float, status: str = "ok", **kept: str) -> str:  # fmt: skip
    """Write one fetch_log row (kept: file_path, fingerprint) and return its id."""
    status = "error" if error else status
    row = {"id": f"f-{uuid.uuid4().hex[:12]}", "source_id": source_id, "fetched_at": fetched_at,
           "status": status, "error": error, "seconds": seconds, **kept}  # fmt: skip
    db.upsert(conn, "fetch_log", [row], ("id",))
    return str(row["id"])


def record(
    conn: sqlite3.Connection, raw: Raw, raw_dir: Path = RAW_DIR, seconds: float = 0.0
) -> Raw:
    """Keep the raw body on disk and write its fetch_log row; returns raw with its ids. A body
    equal to the source's previous good fetch is logged `unchanged`."""
    digest = hashlib.sha256(raw.body).hexdigest()
    previous = conn.execute(PREVIOUS, (raw.source_id,)).fetchone()
    unchanged = raw.status == 200 and previous is not None and previous[0] == digest
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = raw_dir / f"{raw.source_id}_{raw.fetched_at.replace(':', '')}_{digest[:8]}.raw"
    path.write_bytes(raw.body)
    error = None if raw.status == 200 else f"HTTP {raw.status}"
    status = "unchanged" if unchanged else "ok"
    fetch_id = _log(conn, raw.source_id, raw.fetched_at, error, seconds, status,
                    file_path=str(path), fingerprint=digest)  # fmt: skip
    return raw.model_copy(update={"fetch_id": fetch_id, "file_path": str(path),
                                  "fingerprint": digest, "unchanged": unchanged})  # fmt: skip


def fetch(
    source_id: str,
    params: dict[str, str | int] | None = None,
    *,
    path: str = "",
    register: dict[str, Source] | None = None,
    client: httpx.Client | None = None,
    conn: sqlite3.Connection | None = None,
    raw_dir: Path = RAW_DIR,
    max_bytes: int | None = None,
) -> Raw:
    """Fetch a registered source. Refused before sending: unknown id, terms not checked, path
    outside the pattern, not https, host off the allowlist. Failures after sending (redirect off
    the allowlist, size cap, timeout) raise FetchError. With `conn`, the raw body and one
    fetch_log row are kept."""
    source = (register or load_register()).get(source_id)
    if source is None:
        raise SourceError(f"unknown source: {source_id}")
    if source.terms_status != "checked":
        raise SourceError(f"terms not checked for {source_id}")
    source = _at(source, path)
    if why := _refusal(source, source.base_url):
        raise SourceError(why)
    secret = _secret(source)
    started = time.monotonic()
    try:
        url, status, body = _get(client, source, params, max_bytes or source.max_bytes, secret)
    except FetchError as exc:
        error = exc
    except httpx.TimeoutException:
        error = FetchError("timeout")
    except httpx.HTTPError as exc:  # the message may hold the URL, so only the class name is kept
        error = FetchError(type(exc).__name__)
    else:
        raw = Raw(source_id=source_id, url=url, body=body, fetched_at=_now(), status=status)
        return record(conn, raw, raw_dir, time.monotonic() - started) if conn else raw
    if conn:
        _log(conn, source_id, _now(), str(error), time.monotonic() - started)
    raise error
