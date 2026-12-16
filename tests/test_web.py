"""Web search source, tools and evaluation metrics (SPEC 7.6, 11, 14.2).

Offline only: Tavily is replaced by an httpx.MockTransport or a fake source.
Synthetic names and example.* domains only (SPEC 7.5).
"""

import asyncio
import csv
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from talossihteeri import api
from talossihteeri.config import ConfigError, Settings
from talossihteeri.eval import (
    EvalEvent,
    KeyEvidence,
    key_evidence_cited,
    key_evidence_found,
    run_eval,
)
from talossihteeri.evidence import default_store
from talossihteeri.providers.base import (
    Company,
    DataSourceError,
    DomainAllowlist,
    WebSearch,
)
from talossihteeri.providers.web import (
    TAVILY_EXTRACT_URL,
    TAVILY_SEARCH_URL,
    TavilyWebSource,
    host_allowed,
    load_allowlist,
    make_web_search,
    normalize_title,
    normalize_url,
    parse_published,
    url_id,
)
from talossihteeri.schemas import (
    AnalysisResult,
    DroppedResult,
    WebResult,
    WebSearchRecord,
    WebSearchResponse,
)
from talossihteeri.tools import make_web_news_tools, make_web_release_tools
from talossihteeri.trigger import WatchlistError, parse_watchlist
from tests.fake_model import ScriptedLlm, call, rule_fakes, text, text_and_call
from tests.helpers import TESTCO_DOWN, StateContext, quiet_logs, synthetic_sources, temp_settings

SECRET = "tvly-test-secret-key"
START, END = dt.date(2026, 1, 6), dt.date(2026, 1, 13)
DOMAINS = ["news.example", "releases.example", "testco.example"]


def tavily_result(url, title, published, content="snippet", raw="full text"):
    return {
        "url": url,
        "title": title,
        "content": content,
        "raw_content": raw,
        "score": 0.9,
        "published_date": published,
    }


def mock_source(results=None, status=200, raise_exc=None, max_chars=0,
                extract=None, extract_status=200):
    """Tavily stand-in. `seen` records the search request; `seen["extract"]`
    the extract request bodies."""
    seen = {"extract": []}

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TAVILY_EXTRACT_URL:
            seen["extract"].append(json.loads(request.content))
            if extract_status != 200:
                return httpx.Response(extract_status, json={})
            return httpx.Response(200, json={"results": extract or [], "failed_results": []})
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        if raise_exc is not None:
            raise raise_exc(request)
        if status != 200:
            return httpx.Response(status, json={"detail": {"error": "nope"}})
        return httpx.Response(200, json={"query": "q", "results": results or []})

    source = TavilyWebSource(
        SECRET, max_results=5, max_chars=max_chars, transport=httpx.MockTransport(handler)
    )
    return source, seen


class HelperTests(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(
            normalize_url("https://WWW.Testco.example/releases/1/?utm=x#top"),
            "testco.example/releases/1",
        )
        self.assertEqual(url_id("http://testco.example/a"), url_id("https://www.testco.example/a/"))

    def test_normalize_title(self):
        self.assertEqual(
            normalize_title("TestCo Oyj:  Profit warning!"), "testco oyj profit warning"
        )

    def test_host_allowed_includes_subdomains(self):
        self.assertTrue(host_allowed("news.releases.example", ["releases.example"]))
        self.assertTrue(host_allowed("www.releases.example", ["releases.example"]))
        self.assertFalse(host_allowed("evilreleases.example", ["releases.example"]))

    def test_parse_published(self):
        # 22:30 GMT on 12 Jan is 00:30 on 13 Jan in Helsinki (UTC+2).
        self.assertEqual(parse_published("Mon, 12 Jan 2026 22:30:00 GMT"), dt.date(2026, 1, 13))
        self.assertEqual(parse_published("Mon, 12 Jan 2026 08:00:00 GMT"), dt.date(2026, 1, 12))
        self.assertEqual(parse_published("2026-01-12"), dt.date(2026, 1, 12))
        self.assertEqual(parse_published("2026-01-12T21:59:00Z"), dt.date(2026, 1, 12))
        for bad in (None, "", "yesterday", 20260112):
            self.assertIsNone(parse_published(bad))

    def test_load_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "d.yaml"
            path.write_text("news: [WWW.News.example]\nreleases: [releases.example]\n")
            allow = load_allowlist(path)
            self.assertEqual(allow.news, ("news.example",))
            self.assertEqual(allow.releases, ("releases.example",))
            path.write_text("news: ['https://bad.example/x']\nreleases: []\nother: 1\n")
            with self.assertRaises(ConfigError) as ctx:
                load_allowlist(path)
            message = str(ctx.exception)
            self.assertIn("not a bare host name", message)
            self.assertIn("releases: must not be empty", message)
            self.assertIn("unknown key 'other'", message)

    def test_repository_allowlist_is_valid(self):
        allow = load_allowlist(Path(__file__).resolve().parent.parent / "config" / "web_domains.yaml")
        self.assertTrue(allow.releases)

    def test_make_web_search_needs_key(self):
        with self.assertRaises(ConfigError) as ctx:
            make_web_search(Settings(), {}, "unused.yaml")
        self.assertIn("TAVILY_API_KEY", str(ctx.exception))


class QueryNameTests(unittest.TestCase):
    def test_legal_form_is_removed(self):
        from talossihteeri.instructions import query_name
        self.assertEqual(query_name("TestCo Oyj"), "TestCo")
        self.assertEqual(query_name("TestCo Group Oyj"), "TestCo Group")
        self.assertEqual(query_name("TestCo Abp"), "TestCo")
        self.assertEqual(query_name("TestCo Corporation"), "TestCo")
        self.assertEqual(query_name("Oyj"), "Oyj")
        self.assertEqual(query_name("TestCo"), "TestCo")


class TavilySourceTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)

    def search(self, source):
        return asyncio.run(source.search("TestCo Oyj tulosvaroitus", START, END, DOMAINS))

    def test_request_parameters(self):
        source, seen = mock_source([])
        self.search(source)
        self.assertEqual(seen["url"], TAVILY_SEARCH_URL)
        self.assertEqual(seen["auth"], f"Bearer {SECRET}")
        body = seen["body"]
        self.assertEqual(body["query"], "TestCo Oyj tulosvaroitus")
        self.assertEqual(body["start_date"], "2026-01-06")
        self.assertEqual(body["end_date"], "2026-01-13")
        self.assertEqual(body["include_domains"], DOMAINS)
        self.assertIs(body["include_published_date"], True)
        self.assertIs(body["include_raw_content"], True)
        self.assertEqual(body["max_results"], 5)
        self.assertNotIn(SECRET, json.dumps(body))

    def test_results_are_checked_and_dropped_with_reasons(self):
        source, _ = mock_source([
            tavily_result("https://www.testco.example/r/1", "TestCo Oyj issues profit warning",
                          "Mon, 12 Jan 2026 08:00:00 GMT", raw="Full release text."),
            tavily_result("https://testco.example/r/1/", "Duplicate", "Mon, 12 Jan 2026 08:00:00 GMT"),
            tavily_result("https://news.example/a", "Undated story", None),
            tavily_result("https://news.example/b", "Later analysis", "Wed, 14 Jan 2026 08:00:00 GMT"),
            tavily_result("https://news.example/c", "Late evening story", "Tue, 13 Jan 2026 22:30:00 GMT"),
            tavily_result("https://news.example/d", "Old story", "Thu, 01 Jan 2026 08:00:00 GMT"),
            tavily_result("https://other.example/e", "Off-list site", "Mon, 12 Jan 2026 08:00:00 GMT"),
        ])
        response = self.search(source)
        self.assertEqual(len(response.results), 1)
        kept = response.results[0]
        self.assertEqual(kept.source, "testco.example")
        self.assertEqual(kept.published, dt.date(2026, 1, 12))
        self.assertEqual(kept.text, "Full release text.")
        self.assertEqual(kept.id, url_id("https://testco.example/r/1"))
        reasons = {d.title: d.reason for d in response.dropped}
        self.assertEqual(reasons, {
            "Undated story": "no_date",
            "Later analysis": "after_window",
            "Late evening story": "after_window",  # 14 Jan in Helsinki
            "Old story": "before_window",
            "Off-list site": "domain",
        })

    def test_extract_completes_missing_dates_and_texts(self):
        source, seen = mock_source(
            [
                tavily_result("https://news.example/undated", "Undated in search", None, raw=""),
                tavily_result("https://news.example/later", "Dated later by extract", None, raw=""),
                tavily_result("https://news.example/notext", "No text", "2026-01-12", raw=""),
                tavily_result("https://news.example/ok", "Complete", "2026-01-12"),
                tavily_result("https://news.example/old", "Old, no text", "2025-12-01", raw=""),
                tavily_result("https://other.example/x", "Off-list, undated", None, raw=""),
            ],
            extract=[
                {"url": "https://www.news.example/undated/", "raw_content": "Recovered text.",
                 "published_date": "Mon, 12 Jan 2026 08:00:00 GMT"},
                {"url": "https://news.example/later", "raw_content": "Later text.",
                 "published_date": "Wed, 14 Jan 2026 08:00:00 GMT"},
                {"url": "https://news.example/notext", "raw_content": "Extracted text.",
                 "published_date": None},
            ],
        )
        response = self.search(source)
        # One extract call, only for allowlisted results that need it.
        self.assertEqual(len(seen["extract"]), 1)
        self.assertEqual(seen["extract"][0]["urls"], [
            "https://news.example/undated",
            "https://news.example/later",
            "https://news.example/notext",
        ])
        self.assertIs(seen["extract"][0]["include_published_date"], True)
        kept = {r.title: r for r in response.results}
        self.assertEqual(set(kept), {"Undated in search", "No text", "Complete"})
        self.assertEqual(kept["Undated in search"].text, "Recovered text.")
        self.assertEqual(kept["Undated in search"].date_source, "extract")
        self.assertEqual(kept["No text"].text, "Extracted text.")
        self.assertEqual(kept["No text"].date_source, "search")
        reasons = {d.title: d.reason for d in response.dropped}
        self.assertEqual(reasons, {
            "Dated later by extract": "after_window",
            "Old, no text": "before_window",
            "Off-list, undated": "domain",
        })

    def test_date_from_text_stamp(self):
        source, _ = mock_source(
            [
                tavily_result("https://releases.example/r/1", "Stamped release", None,
                              raw="# TestCo order\n\n12.1.2026 14:00:00 EET | TestCo Oyj | Release\n\n"
                                  "Mentions 3.1.2026 inside."),
                tavily_result("https://releases.example/r/2", "Stamped later", None,
                              raw="# TestCo\n\n2026-01-14T09:00 | Release"),
                tavily_result("https://releases.example/r/3", "Date without time", None,
                              raw="# TestCo\n\nOn 12.1.2026 TestCo said..."),
                tavily_result("https://other.example/x", "Off-list stamped", None,
                              raw="12.1.2026 14:00 something"),
            ],
        )
        response = self.search(source)
        self.assertEqual([(r.title, r.published, r.date_source) for r in response.results],
                         [("Stamped release", dt.date(2026, 1, 12), "text")])
        reasons = {d.title: d.reason for d in response.dropped}
        self.assertEqual(reasons, {"Stamped later": "after_window",
                                   "Date without time": "no_date",
                                   "Off-list stamped": "domain"})

    def test_date_from_text_rules(self):
        from talossihteeri.providers.web import date_from_text
        self.assertEqual(date_from_text("x\n10.12.2026 klo 14.00 y"), dt.date(2026, 12, 10))
        self.assertEqual(date_from_text("2026-12-10 14:00"), dt.date(2026, 12, 10))
        self.assertIsNone(date_from_text("on 10.12.2026 the company"))
        self.assertIsNone(date_from_text("x" * 700 + " 10.12.2026 14:00"))
        self.assertIsNone(date_from_text("31.2.2026 14:00"))
        self.assertIsNone(date_from_text(""))

    def test_extract_failure_keeps_search_working(self):
        source, seen = mock_source(
            [tavily_result("https://news.example/undated", "Undated", None, raw=""),
             tavily_result("https://news.example/ok", "Complete", "2026-01-12")],
            extract_status=500,
        )
        response = self.search(source)
        self.assertEqual([r.title for r in response.results], ["Complete"])
        self.assertEqual([d.reason for d in response.dropped], ["no_date"])

    def test_no_extract_when_nothing_is_missing(self):
        source, seen = mock_source(
            [tavily_result("https://news.example/ok", "Complete", "2026-01-12")]
        )
        self.search(source)
        self.assertEqual(seen["extract"], [])

    def test_max_chars_cuts_text(self):
        source, _ = mock_source(
            [tavily_result("https://news.example/a", "T", "2026-01-12", raw="x" * 50)],
            max_chars=10,
        )
        self.assertEqual(self.search(source).results[0].text, "x" * 10)

    def test_http_errors_become_data_source_errors_without_key(self):
        for status, expected in ((401, "API key"), (432, "limit"), (500, "HTTP 500")):
            source, _ = mock_source(status=status)
            with self.assertRaises(DataSourceError) as ctx:
                self.search(source)
            self.assertIn(expected, str(ctx.exception))
            self.assertNotIn(SECRET, str(ctx.exception))

    def test_timeout(self):
        source, _ = mock_source(raise_exc=lambda req: httpx.ReadTimeout("slow", request=req))
        with self.assertRaises(DataSourceError) as ctx:
            self.search(source)
        self.assertIn("timed out", str(ctx.exception))


class FakeWebSource:
    """WebSearchSource returning fixed results; records every call."""

    def __init__(self, results=(), dropped=(), error=None):
        self.response = WebSearchResponse(results=list(results), dropped=list(dropped))
        self.error = error
        self.calls = []

    async def search(self, query, start, end, domains):
        self.calls.append({"query": query, "start": start, "end": end, "domains": domains})
        if self.error:
            raise DataSourceError(self.error)
        return self.response


KEY_RESULT = WebResult(
    id=url_id("https://testco.example/r/1"),
    url="https://testco.example/r/1",
    title="TestCo Oyj issues profit warning",
    published=dt.date(2026, 1, 12),
    source="testco.example",
    snippet="TestCo lowers its outlook.",
    text="FULLTEXT-KEY TestCo Oyj lowers its operating profit outlook for 2026.",
)
OTHER_RESULT = WebResult(
    id=url_id("https://news.example/x"),
    url="https://news.example/x",
    title="Helsinki market report",
    published=dt.date(2026, 1, 13),
    source="news.example",
    snippet="Markets were calm.",
    text="FULLTEXT-OTHER The Helsinki market was calm on Tuesday.",
)
LATE = DroppedResult(
    url="https://news.example/late",
    title="LOOKAHEAD-TITLE Why TestCo fell",
    published="Wed, 14 Jan 2026 08:00:00 GMT",
    reason="after_window",
)


def web_bundle(source):
    return WebSearch(
        source=source,
        allowlist=DomainAllowlist(news=("news.example",), releases=("releases.example",)),
        companies={"TESTCO": Company(name="TestCo Oyj", domains=("testco.example",))},
    )


class WebToolTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.store = default_store()
        self.ctx = StateContext({"event": TESTCO_DOWN.model_dump(mode="json")})

    def test_search_web_news_registers_results_and_hides_dropped(self):
        source = FakeWebSource([KEY_RESULT], [LATE])
        (tool,) = make_web_news_tools(web_bundle(source), self.store)
        out = asyncio.run(tool("TestCo Oyj", "2025-12-01", "2026-02-01", self.ctx))
        self.assertEqual(out["status"], "ok")
        self.assertTrue(out["dates_were_clamped_to_evidence_window"])
        self.assertEqual(source.calls[0]["start"], START)
        self.assertEqual(source.calls[0]["end"], END)
        self.assertEqual(
            source.calls[0]["domains"], ["news.example", "releases.example", "testco.example"]
        )
        item = out["items"][0]
        self.assertEqual(item["evidence_id"], f"web:TESTCO:{KEY_RESULT.id}")
        self.assertIn("FULLTEXT-KEY", item["text"])
        self.assertEqual(out["results_left_out_by_date_or_domain_checks"], 1)
        self.assertNotIn("LOOKAHEAD", json.dumps(out))
        self.assertIn(item["evidence_id"], self.store)
        record = self.store.web_searches[0]
        self.assertEqual(record.tool, "search_web_news")
        self.assertEqual(record.dropped[0].reason, "after_window")

    def test_search_releases_uses_release_domains_only(self):
        source = FakeWebSource([KEY_RESULT])
        (tool,) = make_web_release_tools(web_bundle(source), self.store)
        asyncio.run(tool("TestCo osavuosikatsaus", "2026-01-06", "2026-01-13", self.ctx))
        self.assertEqual(source.calls[0]["domains"], ["releases.example", "testco.example"])

    def test_errors_are_data(self):
        source = FakeWebSource(error="Tavily returned HTTP 500")
        (tool,) = make_web_news_tools(web_bundle(source), self.store)
        out = asyncio.run(tool("TestCo", "2026-01-06", "2026-01-13", self.ctx))
        self.assertEqual(out["status"], "error")
        self.assertIn("HTTP 500", out["message"])
        self.assertEqual(self.store.web_searches[0].error, "Tavily returned HTTP 500")
        out = asyncio.run(tool("   ", "2026-01-06", "2026-01-13", self.ctx))
        self.assertIn("query must not be empty", out["message"])
        out = asyncio.run(tool("TestCo", "13.1.2026", "2026-01-13", self.ctx))
        self.assertIn("YYYY-MM-DD", out["message"])

    def test_budget(self):
        source = FakeWebSource([KEY_RESULT])
        (tool,) = make_web_news_tools(web_bundle(source), self.store)
        for _ in range(4):
            asyncio.run(tool("TestCo", "2026-01-06", "2026-01-13", self.ctx))
        out = asyncio.run(tool("TestCo", "2026-01-06", "2026-01-13", self.ctx))
        self.assertIn("tool call limit", out["message"])
        self.assertEqual(len(source.calls), 4)


class BriefRenderingTests(unittest.TestCase):
    def test_uncited_web_text_is_omitted(self):
        store = default_store()
        key_id = store.add("web", "TESTCO", KEY_RESULT)
        store.add("web", "TESTCO", OTHER_RESULT)
        full = store.render_for_prompt()
        self.assertIn("FULLTEXT-KEY", full)
        self.assertIn("FULLTEXT-OTHER", full)
        brief = store.render_for_prompt({key_id})
        self.assertIn("FULLTEXT-KEY", brief)
        self.assertNotIn("FULLTEXT-OTHER", brief)
        self.assertIn("Markets were calm.", brief)  # snippet stays
        self.assertIn("full text omitted", brief)


class WatchlistWebFieldTests(unittest.TestCase):
    def test_name_and_domains(self):
        wl = parse_watchlist({"items": [{
            "ticker": "TESTCO", "threshold_pct": 4.0, "window_days": 1,
            "name": " TestCo Oyj ", "domains": ["WWW.TestCo.example"],
        }]})
        self.assertEqual(wl.items[0].name, "TestCo Oyj")
        self.assertEqual(wl.items[0].domains, ["testco.example"])

    def test_invalid_domains(self):
        with self.assertRaises(WatchlistError) as ctx:
            parse_watchlist({"items": [{
                "ticker": "TESTCO", "threshold_pct": 4.0, "window_days": 1,
                "name": "", "domains": ["https://testco.example/ir"],
            }]})
        self.assertIn("name must be", str(ctx.exception))
        self.assertIn("not a bare host name", str(ctx.exception))


WEB_WINDOW = {"start_date": "2026-01-06", "end_date": "2026-01-13"}
KEY_ID = f"web:TESTCO:{KEY_RESULT.id}"
OTHER_ID = f"web:TESTCO:{OTHER_RESULT.id}"


class WebPipelineTests(unittest.TestCase):
    """The real ADK tree with web tools and a scripted fake model."""

    def setUp(self):
        quiet_logs(self)

    def test_end_to_end(self):
        source = FakeWebSource([KEY_RESULT, OTHER_RESULT], [LATE])
        sources = synthetic_sources()
        sources.web = web_bundle(source)
        news = ScriptedLlm(steps=[
            call("search_web_news", query="TestCo Oyj tulosvaroitus", **WEB_WINDOW),
            text({"findings": [{"evidence_id": KEY_ID, "relevance": "high",
                                "note": "Profit warning."}], "nothing_found": False}),
        ])
        fundamentals = ScriptedLlm(steps=[
            call("search_releases", query="TestCo Oyj osavuosikatsaus", **WEB_WINDOW),
            text({"findings": [], "nothing_found": True}),
        ])
        writer = ScriptedLlm(steps=[text({
            "event_id": "TESTCO-20260113",
            "summary": "TestCo fell after a profit warning.",
            "hypotheses": [{"claim": "TestCo lowered its outlook.",
                            "evidence_ids": [KEY_ID], "confidence": "high"}],
            "market_context": "The index barely moved.",
            "no_company_specific_cause_found": False,
        })])
        critic = ScriptedLlm(steps=[text_and_call({
            "reviews": [{"hypothesis_index": 0, "evidence_supports_claim": "yes",
                         "verdict": "accept", "reason": "The release says so."}],
            "advice_or_prediction_found": False, "missing_angle": None, "approve": True,
        }, "exit_loop")])
        settings = temp_settings(self, model_overrides={
            "news": news, "fundamentals": fundamentals, "writer": writer, "critic": critic})

        result = asyncio.run(api.analyze_event(TESTCO_DOWN, sources=sources, settings=settings))

        self.assertIsNone(result.error)
        self.assertTrue(result.approved)
        self.assertEqual(result.evidence_mode, "web")
        self.assertEqual([s.tool for s in result.web_searches],
                         ["search_web_news", "search_releases"])
        self.assertEqual(result.cited_evidence[0].evidence_id, KEY_ID)
        # Company details reach the research instructions.
        from tests.fake_model import system_text
        self.assertIn("TestCo Oyj", system_text(news.requests[0]))
        self.assertIn('the company name alone: "TestCo"', system_text(news.requests[0]))
        self.assertIn("testco.example", system_text(news.requests[0]))
        # Writer and critic see the full text of the cited result only.
        for model in (writer, critic):
            prompt = system_text(model.requests[0])
            self.assertIn("FULLTEXT-KEY", prompt)
            self.assertNotIn("FULLTEXT-OTHER", prompt)
        # Dropped (after-window) results never reach any model.
        for model in (news, fundamentals, writer, critic):
            for request in model.requests:
                self.assertNotIn("LOOKAHEAD", system_text(request))
                self.assertNotIn("LOOKAHEAD", str(request.contents))
        log = Path(result.run_dir, "run_log.jsonl").read_text(encoding="utf-8")
        self.assertIn('"author": "web_search"', log)
        self.assertIn("after_window", log)


class KeyEvidenceTests(unittest.TestCase):
    def result(self, kept=(), dropped=(), cited=()):
        store = default_store()
        for r in kept:
            store.add("web", "TESTCO", r)
        return AnalysisResult(
            event=TESTCO_DOWN,
            evidence_mode="web",
            web_searches=[WebSearchRecord(tool="search_web_news", query="q", start=START,
                                          end=END, kept=list(kept), dropped=list(dropped))],
            cited_evidence=[store.get(f"web:TESTCO:{r.id}") for r in cited],
        )

    def test_found_by_url_or_title(self):
        by_url = KeyEvidence(title="Different title", published=dt.date(2026, 1, 12),
                             url="http://www.testco.example/r/1/")
        by_title = KeyEvidence(title="TestCo Oyj issues profit warning.",
                               published=dt.date(2026, 1, 12),
                               url="https://releases.example/copy")
        for key in (by_url, by_title):
            result = self.result(kept=[KEY_RESULT], cited=[KEY_RESULT])
            self.assertEqual(key_evidence_found(result, [key]), "yes")
            self.assertEqual(key_evidence_cited(result, [key]), "yes")

    def test_title_inside_a_longer_result_title(self):
        key = KeyEvidence(title="TestCo Oyj issues profit warning", published=dt.date(2026, 1, 12),
                          url="https://releases.example/copy")
        for title in ("TestCo Oyj issues profit warning | Kauppalehti",
                      "Inside information: TestCo Oyj issues profit warning - TestCo Oyj"):
            hit = KEY_RESULT.model_copy(update={"url": "https://news.example/k", "title": title})
            self.assertEqual(key_evidence_found(self.result(kept=[hit]), [key]), "yes", title)
        # Whole words only, and a short key title must match the whole title.
        partial = KEY_RESULT.model_copy(update={"url": "https://news.example/p",
                                                "title": "TestCo Oyj issues profit warnings"})
        self.assertEqual(key_evidence_found(self.result(kept=[partial]), [key]), "no")
        short = KeyEvidence(title="TestCo profit warning", published=dt.date(2026, 1, 12),
                            url="https://releases.example/short")
        longer = KEY_RESULT.model_copy(update={"url": "https://news.example/s",
                                               "title": "Analysts on TestCo profit warning"})
        self.assertEqual(key_evidence_found(self.result(kept=[longer]), [short]), "no")

    def test_truncated_result_title(self):
        key = KeyEvidence(title="TestCo Oyj issues profit warning for 2026", published=dt.date(2026, 1, 12),
                          url="https://releases.example/copy")
        def found(title):
            hit = KEY_RESULT.model_copy(update={"url": "https://news.example/t", "title": title})
            return key_evidence_found(self.result(kept=[hit]), [key])
        self.assertEqual(found("TestCo Oyj issues profit ..."), "yes")
        self.assertEqual(found("TestCo Oyj issues profit\u2026"), "yes")
        self.assertEqual(found("TestCo Oyj issues profit"), "no")      # not cut: no prefix match
        self.assertEqual(found("TestCo Oyj ..."), "no")                # too short
        self.assertEqual(found("TestCo Oyj issues prof ..."), "no")    # whole words only

    def test_dropped_and_not_found(self):
        key = KeyEvidence(title="Why TestCo fell", published=dt.date(2026, 1, 13),
                          url="https://news.example/late")
        self.assertEqual(key_evidence_found(self.result(kept=[OTHER_RESULT], dropped=[LATE]), [key]),
                         "dropped")
        self.assertEqual(key_evidence_found(self.result(kept=[OTHER_RESULT]), [key]), "no")
        self.assertEqual(key_evidence_cited(self.result(kept=[OTHER_RESULT],
                                                        cited=[OTHER_RESULT]), [key]), "no")

    def test_not_applicable(self):
        result = AnalysisResult(event=TESTCO_DOWN)
        key = KeyEvidence(title="t", published=dt.date(2026, 1, 12), url="https://x.example")
        self.assertEqual(key_evidence_found(result, [key]), "")
        self.assertEqual(key_evidence_found(self.result(kept=[KEY_RESULT]), []), "")

    def test_key_evidence_after_window_is_rejected(self):
        with self.assertRaises(ValueError):
            EvalEvent(id="X", ticker="TESTCO", window_start=dt.date(2026, 1, 12),
                      window_end=dt.date(2026, 1, 13), threshold_pct=4.0, window_days=1,
                      expected_trigger=True, cause_category="profit_warning",
                      expected_cause="c", labelled_by="T", labelled_on=dt.date(2026, 12, 15),
                      key_evidence=[{"title": "t", "published": "2026-01-14",
                                     "url": "https://x.example"}])


class WebEvalTests(unittest.TestCase):
    def test_run_eval_web_mode(self):
        quiet_logs(self)
        event = EvalEvent(
            id="SYNWEB", ticker="TESTCO", index="TESTIDX",
            window_start=dt.date(2026, 1, 12), window_end=dt.date(2026, 1, 13),
            threshold_pct=4.0, window_days=1, expected_trigger=True,
            cause_category="profit_warning", expected_cause="Profit warning.",
            labelled_by="T", labelled_on=dt.date(2026, 12, 15), fixture_set="synthetic",
            company_name="TestCo Oyj", company_domains=["testco.example"],
            key_evidence=[{"title": "TestCo Oyj issues profit warning",
                           "published": "2026-01-12", "url": "https://testco.example/r/1"}],
        )
        source = FakeWebSource([KEY_RESULT], [LATE])
        settings = temp_settings(self, model_overrides=rule_fakes())
        out_dir = asyncio.run(run_eval([event], settings=settings, evidence="web",
                                       web=web_bundle(source)))
        with (out_dir / "summary.csv").open(encoding="utf-8") as fh:
            row = next(csv.DictReader(fh))
        self.assertEqual(row["evidence_mode"], "web")
        self.assertEqual(row["web_searches"], "2")
        self.assertEqual(row["web_kept"], "1")
        self.assertEqual(row["web_dropped_after_window"], "2")
        self.assertEqual(row["key_evidence_found"], "yes")
        self.assertEqual(row["key_evidence_cited"], "yes")
        with (out_dir / "labels.csv").open(encoding="utf-8") as fh:
            label = next(csv.DictReader(fh))
        self.assertEqual(label["key_evidence_found"], "yes")
        self.assertIn("https://testco.example/r/1", label["key_evidence"])


if __name__ == "__main__":
    unittest.main()
