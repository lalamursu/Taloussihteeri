"""Command line interface: python -m talossihteeri {scan,analyze,eval,smoke}.

The CLI is a front end: it goes through talossihteeri.api only and never
builds agents or calls the ADK runner itself (SPEC 4.4).

Exit codes: 0 success, 1 a run or delivery failed, 2 invalid input or
configuration.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import logging
import sys
from pathlib import Path

from talossihteeri.config import (
    DEFAULT_FIXTURES_DIR,
    DEFAULT_WEB_DOMAINS,
    PROJECT_ROOT,
    ConfigError,
    load_settings,
)

logger = logging.getLogger("talossihteeri")

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2

DEFAULT_WATCHLIST = PROJECT_ROOT / "config" / "watchlist.yaml"
EXAMPLE_WATCHLIST = PROJECT_ROOT / "config" / "watchlist.example.yaml"
DEFAULT_DATA = DEFAULT_FIXTURES_DIR / "synthetic"
DEFAULT_EVAL_EVENTS = PROJECT_ROOT / "data" / "eval" / "events.yaml"


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {value!r}") from exc


def _add_scan_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--watchlist",
        type=Path,
        default=None,
        help="watchlist YAML (default: config/watchlist.yaml, else the example)",
    )
    p.add_argument(
        "--data",
        type=Path,
        default=DEFAULT_DATA,
        help="fixture set directory (default: data/fixtures/synthetic)",
    )
    p.add_argument("--as-of", type=_date, help="evaluate the last trading day on or before this date")
    p.add_argument("--from", dest="date_from", type=_date, help="replay range start")
    p.add_argument("--to", dest="date_to", type=_date, help="replay range end")


def _add_evidence_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--evidence",
        choices=["fixture", "web"],
        default="fixture",
        help="where the research agents get evidence: stored fixtures "
        "(default, offline) or web search (Tavily, needs TAVILY_API_KEY)",
    )
    p.add_argument(
        "--domains",
        type=Path,
        default=DEFAULT_WEB_DOMAINS,
        help="domain allowlist for --evidence web (default: config/web_domains.yaml)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m talossihteeri",
        description=(
            "Explains watched stock moves with cited sources. Not investment advice."
        ),
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="log level for messages on stderr (default: WARNING)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="detect threshold-crossing moves (no LLM)")
    _add_scan_args(p_scan)
    p_scan.add_argument("--json", action="store_true", help="print one JSON Event per line")

    p_an = sub.add_parser("analyze", help="scan, then explain each triggered move")
    _add_scan_args(p_an)
    p_an.add_argument("--event-id", help="analyse only this event (e.g. TESTCO-20260113)")
    p_an.add_argument(
        "--deliver",
        action="append",
        choices=["stdout", "telegram"],
        default=[],
        help="extra delivery channel; stdout is always used (repeatable)",
    )
    _add_evidence_args(p_an)

    p_ev = sub.add_parser("eval", help="run the evaluation event set")
    p_ev.add_argument("--events", type=Path, default=DEFAULT_EVAL_EVENTS)
    p_ev.add_argument(
        "--fixtures-root",
        type=Path,
        default=DEFAULT_FIXTURES_DIR,
        help="directory that contains the fixture sets (default: data/fixtures)",
    )
    p_ev.add_argument("--fixture-set", help="only events of this fixture set (e.g. synthetic)")
    p_ev.add_argument("--ids", nargs="+", help="only these evaluation ids")
    _add_evidence_args(p_ev)

    sub.add_parser("smoke", help="live check of every configured Lehmus model")
    return parser


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    # httpx logs full request URLs at INFO level; the Telegram URL contains
    # the bot token. Keep third-party loggers quiet.
    for name in ("httpx", "httpcore", "LiteLLM", "litellm", "google_genai"):
        logging.getLogger(name).setLevel(
            max(logging.WARNING, getattr(logging, level))
        )
    # ADK logs a full traceback at ERROR level when a model call fails, even
    # though the pipeline catches the error and reports it in one line
    # (SPEC 9.5: no traceback spam). Show ADK's own logs only with DEBUG.
    logging.getLogger("google_adk").setLevel(
        logging.DEBUG if level == "DEBUG" else logging.CRITICAL
    )


def _resolve_watchlist(path: Path | None) -> Path:
    if path is not None:
        return path
    if DEFAULT_WATCHLIST.exists():
        return DEFAULT_WATCHLIST
    logger.info("config/watchlist.yaml not found, using the example watchlist")
    return EXAMPLE_WATCHLIST


def _scan(args: argparse.Namespace, settings):
    from talossihteeri import api
    from talossihteeri.providers.fixture import fixture_sources
    from talossihteeri.trigger import load_watchlist

    if args.as_of and (args.date_from or args.date_to):
        raise ValueError("use either --as-of or --from/--to, not both")
    if not args.as_of and not (args.date_from and args.date_to):
        raise ValueError("give --as-of, or both --from and --to")
    watchlist = load_watchlist(_resolve_watchlist(args.watchlist))
    sources = fixture_sources(args.data)
    events = api.scan(
        watchlist,
        sources=sources,
        settings=settings,
        as_of=args.as_of,
        date_from=args.date_from,
        date_to=args.date_to,
    )
    return events, sources, watchlist


def cmd_scan(args: argparse.Namespace, settings) -> int:
    events, _, _ = _scan(args, settings)
    if args.json:
        for e in events:
            print(e.model_dump_json())
        return EXIT_OK
    if not events:
        print("No moves crossed their thresholds.")
        return EXIT_OK
    for e in events:
        idx = "n/a" if e.index_pct_change is None else f"{e.index_pct_change:+.2f} %"
        rel = "n/a" if e.relative_pct is None else f"{e.relative_pct:+.2f} pp"
        print(
            f"{e.event_id}: {e.ticker} {e.pct_change:+.2f} % "
            f"({e.window_start} -> {e.window_end}), index {e.index or '-'} {idx}, "
            f"relative {rel}, threshold {e.threshold_pct:.1f} %"
        )
    return EXIT_OK


def cmd_analyze(args: argparse.Namespace, settings) -> int:
    from talossihteeri import api
    from talossihteeri.delivery import DeliveryError, deliver_stdout, deliver_telegram
    from talossihteeri.render import render_message
    from talossihteeri.runlog import write_message

    use_telegram = "telegram" in args.deliver
    if use_telegram and not (settings.telegram_bot_token and settings.telegram_chat_id):
        # Fail before spending LLM calls.
        raise DeliveryError(
            "Telegram delivery is not configured: set TELEGRAM_BOT_TOKEN and "
            "TELEGRAM_CHAT_ID in .env"
        )
    events, sources, watchlist = _scan(args, settings)
    if args.evidence == "web":
        from talossihteeri.providers.web import company_from, make_web_search

        # Built before any LLM call so a missing key fails early.
        sources.web = make_web_search(
            settings,
            {i.ticker: company_from(i.name, i.domains) for i in watchlist.items},
            args.domains,
        )
    if args.event_id:
        events = [e for e in events if e.event_id == args.event_id]
        if not events:
            print(f"Event {args.event_id} was not triggered in the given dates.")
            return EXIT_FAILED
    if not events:
        print("No moves crossed their thresholds; nothing to analyse.")
        return EXIT_OK

    status = EXIT_OK
    for event in events:
        print(f"Analysing {event.event_id} ...", file=sys.stderr)
        result = asyncio.run(api.analyze_event(event, sources=sources, settings=settings))
        message = render_message(result)
        write_message(Path(result.run_dir), message)
        deliver_stdout(message)
        print(f"(run output: {result.run_dir})", file=sys.stderr)
        if result.error:
            status = EXIT_FAILED
        if use_telegram:
            try:
                deliver_telegram(message, settings)
            except DeliveryError as exc:
                logger.error("%s", exc)
                status = EXIT_FAILED
    return status


def cmd_eval(args: argparse.Namespace, settings) -> int:
    from talossihteeri.eval import load_eval_events, run_eval

    events = load_eval_events(args.events)
    if args.fixture_set:
        events = [e for e in events if e.fixture_set == args.fixture_set]
    if args.ids:
        events = [e for e in events if e.id in set(args.ids)]
    if not events:
        print("No evaluation events selected.")
        return EXIT_USAGE
    out_dir = asyncio.run(
        run_eval(
            events,
            settings=settings,
            fixtures_root=args.fixtures_root,
            evidence=args.evidence,
            domains_path=args.domains,
        )
    )
    print(f"Evaluation written to {out_dir}")
    print((out_dir / "summary.csv").read_text(encoding="utf-8"))
    return EXIT_OK


def cmd_smoke(args: argparse.Namespace, settings) -> int:
    from talossihteeri import api

    report = asyncio.run(api.smoke(settings))
    print(json.dumps(report, indent=2))
    if report["status"] == "skipped":
        print(f"SKIPPED: {report['reason']}", file=sys.stderr)
        return EXIT_OK
    return EXIT_OK if report["status"] == "ok" else EXIT_FAILED


COMMANDS = {"scan": cmd_scan, "analyze": cmd_analyze, "eval": cmd_eval, "smoke": cmd_smoke}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.log_level)
    from talossihteeri.delivery import DeliveryError
    from talossihteeri.eval import EvalError
    from talossihteeri.providers.base import DataSourceError
    from talossihteeri.trigger import WatchlistError

    try:
        settings = load_settings()
        return COMMANDS[args.command](args, settings)
    except (ConfigError, WatchlistError, EvalError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (DataSourceError, DeliveryError, NotImplementedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
