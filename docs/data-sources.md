# External data sources: comparison and recommendation

Status: background comparison written on 2026-12-14, before the
decisions. Decided since then (`docs/decisions.md`, SPEC 1.2): Tavily web
search for news and releases; prices from Nasdaq CSV files committed by
hand; no live price source. The other recommendations in section 4
(EODHD, a Nasdaq release feed, an archive) were not adopted for the course
project and remain notes for post-course work.
Facts were read from the vendors' own pages on 2026-12-14 unless marked
otherwise. Prices and limits change: check them again before paying.

## 1. What the data is for

The agents fetch evidence from external sources (RAG). The hand-collected
data in `data/fixtures/real/` is verified ground truth: evaluation compares
an analysis built from external sources with it. That gives two uses with
different requirements:

| Use | Needs |
|---|---|
| Live pipeline (daily, Telegram bot) | End-of-day prices for watched Helsinki tickers and the index; releases and news from the last few days; a list of Helsinki symbols (bot: "any Helsinki stock") |
| Evaluation (historical windows) | Search by **date range**, so that nothing published after `window_end` is visible (SPEC 7.1 look-ahead rule) |

Evidence in order of value for Helsinki stocks:

1. **Stock exchange releases.** Inside information must be published (MAR),
   so the cause of a large company-specific move is usually a release.
2. **News.** Market-wide moves, analyst actions, sector news.
3. **Quarterly figures.** These are published in interim reports, i.e. in
   releases; no separate fundamentals feed is needed at first.

## 2. Candidates

### 2.1 Prices

| Source | Helsinki | Free tier | Paid | Licence | Notes |
|---|---|---|---|---|---|
| **EODHD** | Ticker pages such as `SFOODS.HE` exist; exchange code not yet confirmed through the API | 20 calls/day, 1 year of history | EOD Historical €19.99/mo (€199.90/yr): 30+ years, 100,000 calls/day, News API included | Personal plans "personal use only"; commercial plans separate | `exchange-symbol-list` endpoint gives the symbol list (1 call) |
| **Twelve Data** | XHEL listed; minimum plan **Pro** (individual) or Venture (business) | Basic covers 3 markets, not XHEL | Pro from $99/mo | Individual plans: data "not shown to anyone outside" your own company or institution | Too expensive, and the licence rules out showing data to bot users |
| **yfinance (Yahoo)** | Yes (unofficial) | Free | none | Project README: Yahoo API "intended for personal use only" | Unofficial endpoints that change without notice; not a default for a public repo |
| **Nasdaq data products** | Yes | none | Licensed, paid. A third-party source cites €1,260/mo for the Nordic Equity Web API (not verified) | Internal use; redistribution priced separately | Out of reach |

### 2.2 Stock exchange releases

| Source | Live | History by date | Machine-readable | Terms |
|---|---|---|---|---|
| **Nasdaq CNS RSS** (`api.news.eu.nasdaq.com/news/rss/...`) | Yes, near real time; poll at most every 30 s | No: latest items only (the Nordic news feed held 20) | RSS | No terms on the feed page |
| **OAM** (`oam.fi`, official archive of regulated releases from Finnish issuers, run by Nasdaq Helsinki) | Lists the latest releases | Web search (filters not confirmed) | Web UI with Excel export; no API or RSS seen | No terms page found |
| Nasdaq company-news web page backend | | Probably | Undocumented JSON | Not tested and not to be used until Nasdaq's terms are checked |
| **EODHD News API** | Yes | `from`/`to` per ticker (`s=`), max 31-day window with `direction=1` | JSON | As EODHD above; each request costs 5 calls + 5 per ticker. **Helsinki coverage not confirmed** |
| Distributors (Cision, Notified/GlobeNewswire) | Company feeds may exist | Unknown | Unknown | Not checked |

Checked 2026-12-15: the RSS page (subscribe.news.eu.nasdaq.com/rss) lists
only `mainMarketNotices`, `firstNorthNotices`, `itNotices` and
`nasdaqNordicNews`. They carry exchange notices (listings of bonds and
derivatives) and Nasdaq's own news, not issuers' company announcements;
items have no issuer field; each feed returns the latest 20 items; no
filter parameters, no history and no terms of use are documented. No public
CNS feed of Helsinki company announcements was found. Reading releases
from Nasdaq would therefore mean the undocumented backend of the company
news pages (not to be used without Nasdaq's permission) or a licensed data
product. Not done.

### 2.3 Web search (news and anything else)

| | Tavily | Exa | Brave Search API |
|---|---|---|---|
| Date range | `start_date`, `end_date` on publish date; undated results kept unless `filter_by_published_date: true` | `startPublishedDate`, `endPublishedDate` | `freshness=YYYY-MM-DDtoYYYY-MM-DD`; docs do not say whether publish or crawl date |
| Domain filter | `include_domains` (max 300), hard filter by default | `includeDomains` (max 1,200) | none; `site:` in the query |
| Free | 1,000 credits/month (basic search = 1 credit) | $10 credits/month (up to 2,500 lite searches) | about $5/month (pages disagree: $5 vs $20) |
| Paid | $0.008/credit, or $30/mo for 4,000 | $4-7 per 1,000 searches | $5 per 1,000 |
| Terms | Internal business purposes; no storage ban found | Not read (PDF) | API terms not found |

## 3. Look-ahead with external sources

Publish-date filters depend on the provider's date metadata. They let
through undated pages, wrong dates and pages updated after the event (for
example an article that already explains the move). The tools must therefore
check dates themselves, as the fixture provider does now:

- drop any result without a parseable publish date, or dated after `window_end`;
- keep the date's origin with the evidence item, so evaluation can report
  how many items were dropped and why;
- use a domain allowlist (Finnish financial media, the issuer's own site,
  release distributors): less noise, smaller prompt-injection surface.

## 4. Recommendation

1. **Prices: EODHD**, behind the existing `PriceSource` protocol. Each
   operator brings their own API key (`EODHD_API_KEY`), which fits the
   self-hosted bot: the repository distributes no data. The free tier is
   enough for development: cache prices locally, one call per ticker per
   day, about 15 tickers. EOD Historical (€19.99/mo) for real use; it also
   includes the News API. First check: one `exchanges-list` call to confirm
   the Helsinki code and coverage.
2. **Releases: Nasdaq CNS RSS for live use, plus our own archive.** Store
   every release the poller sees (title, time, issuer, URL, category; no
   full texts, SPEC 7.3). The RSS has no history, but the archive builds up
   from the day the poller starts and becomes evaluation material later.
   For older windows, test EODHD News for `.HE` releases first. In parallel,
   ask Nasdaq/OAM whether automated access to the archive is allowed.
3. **Web search: Tavily** for news: real publish-date range, hard domain
   filter, 1,000 free searches a month. At 2-4 searches per analysis that is
   250-500 analyses a month. Exa is a close second; Brave is ruled out
   (unclear date semantics, no domain filter).
4. **Quarterly figures from releases**, no separate fundamentals feed
   (EODHD Fundamentals €59.99/mo is not worth it at this stage).
5. **Not recommended:** Twelve Data (price and licence), yfinance
   (unofficial, personal use only), any scraping or undocumented endpoint
   without permission.

Running cost: €0 for development (free tiers); about €20/month for real use
(EODHD EOD Historical; Tavily free tier).

## 5. Open questions (humans)

- **Licence for bot users.** EODHD's personal plans are for personal use.
  Is showing prices to a handful of approved bot users "personal use"?
  Ask EODHD support. Every price vendor has the same question.
- **Historical releases.** Is there a permitted machine-readable route to
  releases by date range (OAM, Nasdaq), or is EODHD News enough?
- **SPEC.** Done: SPEC 1.2 (15.12.2026) describes web search evidence and
  records decision D1.

## 6. Architecture consequences

- New providers implement the existing protocols: `EodhdPriceSource`,
  `CnsReleaseSource` (RSS poller + local archive), `TavilyNewsSource`. New
  evidence kinds are registered as usual (SPEC 8.3).
- A local SQLite store holds the price cache and the release archive. The
  bot's store (users, watchlists, notifications) can share the database
  file, in separate tables.
- Fixture providers stay: offline tests, demo, and ground truth.
- Evaluation runs agents on external providers for historical windows and
  compares with the labelled causes in `data/eval/events.yaml`.

## Sources

- EODHD: [pricing](https://eodhd.com/pricing),
  [news API](https://eodhd.com/financial-apis/stock-market-financial-news-api),
  [EOD API](https://eodhd.com/financial-apis/api-for-historical-data-and-volumes),
  [exchanges and symbols](https://eodhd.com/financial-apis/exchanges-api-list-of-tickers-and-trading-hours),
  [commercial vs personal](https://eodhd.com/financial-apis/commercial-vs-personal-license-use),
  [SFOODS.HE](https://eodhd.com/financial-summary/SFOODS.HE)
- Twelve Data: [pricing](https://twelvedata.com/pricing),
  [exchanges](https://twelvedata.com/exchanges),
  [XHEL](https://twelvedata.com/exchanges/xhel),
  [commercial and personal usage](https://support.twelvedata.com/en/articles/5332349-commercial-and-personal-usage)
- Nasdaq: [CNS RSS feeds](https://subscribe.news.eu.nasdaq.com/rss),
  [Nordic news feed](https://api.news.eu.nasdaq.com/news/rss/nasdaqNordicNews),
  [HistoricalView](https://www.nasdaq.com/solutions/data/nasdaq-nordic-baltic-historicalview),
  [Nordic/Baltic request form](https://nasdaqtrader.com/content/AdministrationSupport/AgreementsData/Nordic_Baltic_Request_Form.pdf),
  [Nordic Equity Web API fee, third-party](https://github.com/Nils-henrik/Dividend-Lab/issues/444)
- OAM: [oam.fi](https://www.oam.fi/)
- yfinance: [README](https://raw.githubusercontent.com/ranaroussi/yfinance/main/README.md)
- Tavily: [search API](https://docs.tavily.com/documentation/api-reference/endpoint/search),
  [pricing](https://tavily.com/pricing), [terms](https://tavily.com/terms)
- Exa: [search API](https://docs.exa.ai/reference/search),
  [pricing](https://exa.ai/pricing)
- Brave: [web search API](https://api-dashboard.search.brave.com/app/documentation/web-search/query),
  [pricing](https://api-dashboard.search.brave.com/documentation/pricing)
