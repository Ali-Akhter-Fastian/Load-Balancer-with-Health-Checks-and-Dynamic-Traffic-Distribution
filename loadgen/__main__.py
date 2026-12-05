"""python3 -m loadgen http://10.5.1.20:8080/ -c 50 -d 30 [--json out.json]"""

from __future__ import annotations

import argparse
import json
import sys

from .core import LoadConfig, format_report, format_timeline, run_load


def parse_window(text: str) -> tuple[str, tuple[float, float]]:
    try:
        name, span = text.split("=", 1)
        start, end = span.split(":", 1)
        return name, (float(start), float(end))
    except ValueError:
        raise argparse.ArgumentTypeError(f"window must look like name=START:END, got {text!r}") from None


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python3 -m loadgen", description="HTTP/1.1 load generator")
    p.add_argument("url", help="e.g. http://10.5.1.20:8080/")
    p.add_argument("-c", "--connections", type=int, default=50, help="concurrent keep-alive connections")
    p.add_argument("-d", "--duration", type=float, default=30.0, help="test length in seconds")
    p.add_argument("-p", "--processes", type=int, default=1, help="worker processes")
    p.add_argument("--timeout", type=float, default=5.0, help="per-request timeout in seconds")
    p.add_argument("--rate", type=float, default=0.0, help="total request rate (0 = as fast as possible)")
    p.add_argument("--no-keepalive", action="store_true", help="new TCP connection for every request")
    p.add_argument("--start-at", type=float, default=0.0, help="wall-clock epoch to start (for synchronised runs)")
    p.add_argument("--window", action="append", type=parse_window, default=[],
                   help="extra summary for a time window, e.g. steady=5:30 (seconds from start)")
    p.add_argument("--json", metavar="FILE", help="write the full result as JSON ('-' for stdout)")
    p.add_argument("--quiet", action="store_true", help="do not print the human-readable report")
    p.add_argument("--timeline", action="store_true", help="also print a per-second table (requests per backend)")
    args = p.parse_args(argv)

    cfg = LoadConfig(url=args.url, connections=args.connections, duration=args.duration,
                     processes=args.processes, timeout=args.timeout, rate=args.rate,
                     keepalive=not args.no_keepalive, start_at=args.start_at, windows=dict(args.window))
    result = run_load(cfg)
    out = sys.stderr if args.json == "-" else sys.stdout
    if args.timeline:
        print(format_timeline(result) + "\n", file=out)
    if not args.quiet:
        print(format_report(result), file=out)
    if args.json == "-":
        json.dump(result, sys.stdout)
        sys.stdout.write("\n")
    elif args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1)


if __name__ == "__main__":
    main()
