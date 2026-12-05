"""python3 -m backend --name b1 --port 5001 --delay-ms 10"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal

from .server import BackendApp

log = logging.getLogger("backend")


async def run(args: argparse.Namespace) -> None:
    app = await BackendApp(args.name, delay_ms=args.delay_ms, jitter_ms=args.jitter_ms,
                           max_concurrency=args.max_concurrency).start(args.host, args.port)
    log.info("backend %s listening on %s:%d (delay %.1f ms, jitter %.1f ms)", args.name, args.host, app.port,
             args.delay_ms, args.jitter_ms)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    await app.close()


def main() -> None:
    p = argparse.ArgumentParser(prog="python3 -m backend", description="Demo HTTP backend server")
    p.add_argument("--name", default=os.environ.get("BACKEND_NAME", "b1"))
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=int(os.environ.get("BACKEND_PORT", 5001)))
    p.add_argument("--delay-ms", type=float, default=float(os.environ.get("BACKEND_DELAY_MS", 0)),
                   help="artificial processing delay per request")
    p.add_argument("--jitter-ms", type=float, default=float(os.environ.get("BACKEND_JITTER_MS", 0)),
                   help="extra random delay 0..N ms")
    p.add_argument("--max-concurrency", type=int, default=int(os.environ.get("BACKEND_MAX_CONCURRENCY", 0)),
                   help="requests processed in parallel (0 = unlimited); extra requests queue")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
