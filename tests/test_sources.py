"""fetch() only reaches registered, checked, allow-listed https sources."""

import httpx
import pytest

from signal380 import sources
from signal380.sources import Source, SourceError, fetch, is_set_up, load_register


def source(**over: object) -> Source:
    base: dict[str, object] = {
        "id": "s1",
        "base_url": "https://opendata.elia.be/api/x",
        "allowed_hosts": ["opendata.elia.be"],
        "refresh_min": 15,
        "terms_status": "checked",
    }
    return Source(**{**base, **over})  # type: ignore[arg-type]


def client(status: int = 200, body: bytes = b"{}") -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(status, content=body))
    )


def test_register_lists_the_elia_imbalance_dataset() -> None:
    s = load_register()["elia_od_imbalance"]
    assert s.terms_status == "checked"
    assert s.base_url.startswith("https://opendata.elia.be/") and "/ods134/" in s.base_url


def test_unknown_source_is_refused() -> None:
    with pytest.raises(SourceError, match="unknown"):
        fetch("nope", register={"s1": source()}, client=client())


def test_terms_not_checked_is_refused() -> None:
    with pytest.raises(SourceError, match="terms"):
        fetch("s1", register={"s1": source(terms_status="to_check")}, client=client())


def test_host_off_the_allowlist_is_refused() -> None:
    reg = {"s1": source(base_url="https://evil.example/api")}
    with pytest.raises(SourceError, match="host"):
        fetch("s1", register=reg, client=client())


def test_plain_http_is_refused() -> None:
    reg = {"s1": source(base_url="http://opendata.elia.be/api")}
    with pytest.raises(SourceError, match="https"):
        fetch("s1", register=reg, client=client())


def test_fetch_returns_body_status_and_utc_fetch_time() -> None:
    raw = fetch("s1", {"limit": 3}, register={"s1": source()}, client=client(body=b'{"a":1}'))
    assert raw.body == b'{"a":1}' and raw.status == 200
    assert raw.fetched_at.endswith("Z") and "limit=3" in raw.url


def test_a_source_that_needs_a_key_is_set_up_only_with_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "load_dotenv", lambda: False)
    needs_key = source(auth_env="SOME_TOKEN", auth_param="key")
    monkeypatch.delenv("SOME_TOKEN", raising=False)
    assert not is_set_up(needs_key)
    monkeypatch.setenv("SOME_TOKEN", "  ")
    assert not is_set_up(needs_key)
    monkeypatch.setenv("SOME_TOKEN", "x")
    assert is_set_up(needs_key)
    assert is_set_up(source())


def test_the_register_opens_every_elia_dataset_but_nothing_else() -> None:
    s = load_register()["elia_od_catalogue"]
    assert (s.terms_status, s.auth_env, s.timeout_s) == ("checked", None, 60)
    raw = fetch("elia_od_catalogue", client=client(), path="open-data-news/records")
    assert raw.url.endswith("/catalog/datasets/open-data-news/records")
