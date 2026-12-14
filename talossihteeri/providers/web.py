"""Web search source: Tavily Search API (SPEC 7.6, decision D1).

Tavily API facts used here were read from Tavily's documentation on
2026-12-15 (docs.tavily.com, endpoints /search and API credits):

- `POST https://api.tavily.com/search`, JSON body, key as
  `Authorization: Bearer <key>`.
- `start_date` / `end_date` (YYYY-MM-DD) filter by publish date.
- `include_published_date: true` adds `published_date` to each result:
  Tavily's estimate of when the page was published or last updated, in
  RFC 822 form (for example "Tue, 11 Mar 2025 17:00:00 GMT"), or null.
- `include_domains` is a hard filter by default (max 300 domains).
- `include_raw_content: true` returns the page text (markdown) in
  `raw_content` in the same request; no extra credit is documented.
- `max_results` 0-20. A basic search costs one credit.
- `POST https://api.tavily.com/extract` takes 1-20 `urls` and, with
  `include_published_date: true`, returns `published_date` and
  `raw_content` per URL; failed URLs come in `failed_results`. Every 5
  successful basic extractions cost one credit; failures are not charged.

Observed on 2026-12-15 with real Helsinki cases: a search with
`include_domains` often returns allowlisted pages without `published_date`
and without `raw_content`, although the same pages carry both in an
unrestricted search. Such results are therefore completed with one extract
call per search before the checks below. Some release pages (for example on
sttinfo.fi) have no date metadata even then, but print the publication
stamp under the title ("10.12.2026 14:00:00 EET"); as a last resort the
date is read from such a stamp at the start of the page text
(`date_from_text`). Anything still undated is dropped.

Tavily's own date filter is not trusted alone: every result is checked here
again (date inside [start, end], host on the allowlist), and results without
a parseable date are dropped (look-ahead rule, SPEC 7.1). Dropped results
are returned with the reason so that evaluation can count them.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml

from talossihteeri.config import WEB_TIMEOUT_S, ConfigError, Settings
from talossihteeri.providers.base import (
    Company,
    DataSourceError,
    DomainAllowlist,
    WebSearch,
)
from talossihteeri.schemas import DroppedResult, WebResult, WebSearchResponse

logger = logging.getLogger(__name__)

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_EXTRACT_URL = "https://api.tavily.com/extract"
MAX_EXTRACT_URLS = 20
MAX_QUERY_CHARS = 400
MAX_INCLUDE_DOMAINS = 300

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        _LOCAL_TZ: dt.tzinfo = ZoneInfo("Europe/Helsinki")
    except ZoneInfoNotFoundError:  # pragma: no cover - no tz database
        _LOCAL_TZ = dt.timezone.utc
except ImportError:  # pragma: no cover - Python < 3.9
    _LOCAL_TZ = dt.timezone.utc

_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


# --- URLs, titles and domains -----------------------------------------------------


def _bare_host(host: str) -> str:
    host = host.strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def normalize_url(url: str) -> str:
    """Lowercase host without www., no scheme, query, fragment or trailing
    slash. Used for stable evidence IDs and key-evidence matching."""
    parts = urlsplit(url.strip())
    host = _bare_host(parts.hostname or "")
    path = parts.path.rstrip("/")
    return f"{host}{path}"


def url_id(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()[:12]


def normalize_title(title: str) -> str:
    text = _PUNCT_RE.sub(" ", title.casefold())
    return _SPACE_RE.sub(" ", text).strip()


def host_of(url: str) -> str:
    return _bare_host(urlsplit(url.strip()).hostname or "")


def normalize_domain(domain: str) -> str:
    """Validate and normalise one allowlist entry (bare host name)."""
    value = _bare_host(str(domain))
    if not _DOMAIN_RE.match(value):
        raise ValueError(f"not a bare host name: {domain!r}")
    return value


def host_allowed(host: str, domains: list[str] | tuple[str, ...]) -> bool:
    host = _bare_host(host)
    return any(host == d or host.endswith("." + d) for d in domains)


def load_allowlist(path: Path | str) -> DomainAllowlist:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"domain allowlist not found: {path}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read domain allowlist {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping with 'news' and 'releases'")
    errors: list[str] = []
    lists: dict[str, tuple[str, ...]] = {}
    for key in ("news", "releases"):
        raw = data.get(key) or []
        if not isinstance(raw, list):
            errors.append(f"{key}: must be a list")
            continue
        values = []
        for entry in raw:
            try:
                values.append(normalize_domain(entry))
            except ValueError as exc:
                errors.append(f"{key}: {exc}")
        lists[key] = tuple(dict.fromkeys(values))
    for key in sorted(set(data) - {"news", "releases"}):
        errors.append(f"unknown key {key!r}")
    if "releases" in lists and not lists["releases"]:
        errors.append("releases: must not be empty")
    if errors:
        raise ConfigError(f"invalid domain allowlist {path}:\n  " + "\n  ".join(errors))
    return DomainAllowlist(news=lists["news"], releases=lists["releases"])


# --- dates --------------------------------------------------------------------


def parse_published(value: Any) -> dt.date | None:
    """Publish date as a Helsinki calendar date, or None if unparseable.

    Accepts RFC 822 ("Tue, 11 Mar 2025 17:00:00 GMT", Tavily's format) and
    ISO 8601 ("2025-03-11", "2025-03-11T17:00:00Z"). A time with a zone is
    converted to Europe/Helsinki before taking the date.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    moment: dt.datetime | None = None
    try:
        moment = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        moment = None
    if moment is None:
        try:
            moment = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                return dt.date.fromisoformat(text)
            except ValueError:
                return None
    if moment.tzinfo is None:
        return moment.date()
    return moment.astimezone(_LOCAL_TZ).date()


# Publication stamp at the start of a page: a date WITH a time, Finnish
# (10.12.2026 14:00, 10.12.2026 klo 14.00) or ISO (2026-12-10 14:00,
# 2026-12-10T14:00). Dates without a time are not used: they are often dates
# mentioned in the text, not the publication time.
_STAMP_RE = re.compile(
    r"\b(?:(\d{1,2})\.(\d{1,2})\.(\d{4})|(\d{4})-(\d{2})-(\d{2}))"
    r"(?:\s+klo)?[\sT]+([01]?\d|2[0-3])[:.]([0-5]\d)\b"
)
STAMP_SEARCH_CHARS = 600


def date_from_text(text: str) -> dt.date | None:
    """Publication date from a stamp in the first STAMP_SEARCH_CHARS
    characters of a page text, or None. Stamps are taken as Helsinki time."""
    match = _STAMP_RE.search((text or "")[:STAMP_SEARCH_CHARS])
    if match is None:
        return None
    d, m, y, iy, im, iday = match.group(1, 2, 3, 4, 5, 6)
    try:
        if y:
            return dt.date(int(y), int(m), int(d))
        return dt.date(int(iy), int(im), int(iday))
    except ValueError:
        return None


# --- Tavily -------------------------------------------------------------------


class TavilyWebSource:
    """WebSearchSource over the Tavily Search API."""

    def __init__(
        self,
        api_key: str,
        *,
        max_results: int = 5,
        max_chars: int = 0,
        timeout_s: float = WEB_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ConfigError("TAVILY_API_KEY is not set")
        self._api_key = api_key
        self.max_results = max_results
        self.max_chars = max_chars
        self.timeout_s = timeout_s
        # Tests pass an httpx.MockTransport; production uses the default.
        self._transport = transport

    def _body(
        self, query: str, start: dt.date, end: dt.date, domains: list[str]
    ) -> dict[str, Any]:
        return {
            "query": query,
            "topic": "general",
            "search_depth": "basic",
            "max_results": self.max_results,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "include_published_date": True,
            "include_raw_content": True,
            "include_domains": domains[:MAX_INCLUDE_DOMAINS],
            "include_answer": False,
            "include_images": False,
        }

    async def search(
        self, query: str, start: dt.date, end: dt.date, domains: list[str]
    ) -> WebSearchResponse:
        if not domains:
            raise DataSourceError("no domains to search")
        body = self._body(query, start, end, domains)
        async with httpx.AsyncClient(
            timeout=self.timeout_s, transport=self._transport
        ) as client:
            payload = await self._post(client, TAVILY_SEARCH_URL, body)
            raw_results = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(raw_results, list):
                raise DataSourceError("Tavily response has no 'results' list")
            raw_results = [r for r in raw_results if isinstance(r, dict)]
            await self._complete(client, raw_results, start, end, domains)
        return self._check(raw_results, start, end, domains)

    async def _post(
        self, client: httpx.AsyncClient, url: str, body: dict[str, Any]
    ) -> Any:
        try:
            response = await client.post(
                url, json=body, headers={"Authorization": f"Bearer {self._api_key}"}
            )
        except httpx.TimeoutException as exc:
            raise DataSourceError("Tavily request timed out") from exc
        except httpx.HTTPError as exc:
            raise DataSourceError(
                f"Tavily request failed: {type(exc).__name__}"
            ) from exc
        if response.status_code != 200:
            raise DataSourceError(_status_message(response.status_code))
        try:
            return response.json()
        except ValueError as exc:
            raise DataSourceError("Tavily returned invalid JSON") from exc

    async def _complete(
        self,
        client: httpx.AsyncClient,
        raw_results: list[dict[str, Any]],
        start: dt.date,
        end: dt.date,
        domains: list[str],
    ) -> None:
        """Fill in a missing publish date or page text with one extract call.

        Only allowlisted results without a date, or dated inside the window
        but without text, are extracted. A failure is logged and leaves the
        results as they were (an undated result is then dropped).
        """
        todo: dict[str, dict[str, Any]] = {}
        for raw in raw_results:
            url = str(raw.get("url") or "").strip()
            if not url or not host_allowed(host_of(url), domains):
                continue
            published = parse_published(raw.get("published_date"))
            if published is None or (
                start <= published <= end and not raw.get("raw_content")
            ):
                todo.setdefault(normalize_url(url), raw)
        if not todo:
            return
        urls = [str(r["url"]).strip() for r in todo.values()][:MAX_EXTRACT_URLS]
        try:
            payload = await self._post(
                client,
                TAVILY_EXTRACT_URL,
                {
                    "urls": urls,
                    "include_published_date": True,
                    "format": "markdown",
                    "extract_depth": "basic",
                },
            )
        except DataSourceError as exc:
            logger.warning("Tavily extract failed: %s", exc)
            return
        extracted = payload.get("results") if isinstance(payload, dict) else None
        for item in extracted if isinstance(extracted, list) else []:
            if not isinstance(item, dict):
                continue
            raw = todo.get(normalize_url(str(item.get("url") or "")))
            if raw is None:
                continue
            if parse_published(raw.get("published_date")) is None and parse_published(
                item.get("published_date")
            ):
                raw["published_date"] = item["published_date"]
                raw["_date_source"] = "extract"
            if not raw.get("raw_content") and item.get("raw_content"):
                raw["raw_content"] = item["raw_content"]

    def _check(
        self,
        raw_results: list[Any],
        start: dt.date,
        end: dt.date,
        domains: list[str],
    ) -> WebSearchResponse:
        kept: dict[str, WebResult] = {}
        dropped: list[DroppedResult] = []
        for raw in raw_results:
            if not isinstance(raw, dict):
                continue
            url = str(raw.get("url") or "").strip()
            if not url:
                continue
            title = str(raw.get("title") or "").strip() or url
            published_raw = raw.get("published_date")
            published = parse_published(published_raw)
            if published is None and host_allowed(host_of(url), domains):
                published = date_from_text(str(raw.get("raw_content") or ""))
                if published is not None:
                    raw["_date_source"] = "text"
            reason = None
            if not host_allowed(host_of(url), domains):
                reason = "domain"
            elif published is None:
                reason = "no_date"
            elif published > end:
                reason = "after_window"
            elif published < start:
                reason = "before_window"
            if reason is not None:
                dropped.append(
                    DroppedResult(
                        url=url,
                        title=title,
                        published=str(published_raw) if published_raw else None,
                        reason=reason,
                    )
                )
                continue
            text = str(raw.get("raw_content") or "")
            if self.max_chars and len(text) > self.max_chars:
                text = text[: self.max_chars]
            result = WebResult(
                id=url_id(url),
                url=url,
                title=title,
                published=published,
                source=host_of(url),
                snippet=str(raw.get("content") or ""),
                text=text,
                date_source=raw.get("_date_source", "search"),
            )
            kept.setdefault(result.id, result)
        results = sorted(kept.values(), key=lambda r: (r.published, r.id))
        return WebSearchResponse(results=results, dropped=dropped)


def _status_message(status: int) -> str:
    if status == 401:
        return "Tavily rejected the API key (HTTP 401)"
    if status in (429, 432, 433):
        return f"Tavily usage or rate limit reached (HTTP {status})"
    return f"Tavily returned HTTP {status}"


def make_web_search(
    settings: Settings,
    companies: dict[str, Company],
    allowlist_path: Path | str,
) -> WebSearch:
    """Build the web search bundle for `--evidence web`.

    Raises ConfigError before any work if the key or the allowlist is missing.
    """
    if not settings.tavily_api_key:
        raise ConfigError(
            "TAVILY_API_KEY is not set; it is required for --evidence web. "
            "Add it to .env."
        )
    allowlist = load_allowlist(allowlist_path)
    source = TavilyWebSource(
        settings.tavily_api_key,
        max_results=settings.web_max_results,
        max_chars=settings.web_max_chars,
    )
    return WebSearch(source=source, allowlist=allowlist, companies=companies)


def company_from(name: str | None, domains: list[str]) -> Company:
    return Company(
        name=name.strip() if name and name.strip() else None,
        domains=tuple(normalize_domain(d) for d in domains),
    )
