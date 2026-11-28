"""CLI entrypoint for `graphify-autocomplete-server`."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .app import run_server
from .config import ServerConfig


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="graphify-autocomplete-server",
        description="Background AI autocomplete server backed by Graphify knowledge graphs.",
    )
    parser.add_argument("--host", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, help="Bind port (default: 42890)")
    parser.add_argument("--socket", dest="unix_socket", help="Optional Unix domain socket path")
    parser.add_argument("--workspace", help="Default workspace root to preload on startup")
    parser.add_argument("--graphify-dir", help="Graphify output dir name (default: graphify-out)")
    parser.add_argument(
        "--provider",
        choices=["gemini", "openai", "anthropic", "mock"],
        help="LLM provider backend",
    )
    parser.add_argument("--model", help="Override provider model name")
    parser.add_argument("--base-url", help="Override provider base URL (e.g. Ollama/vLLM)")
    parser.add_argument("--watch-interval", type=float, help="Watcher poll interval in seconds")
    parser.add_argument("--log-level", help="Logging level (DEBUG, INFO, WARNING, ERROR)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = ServerConfig.from_env()

    if args.host:
        cfg.host = args.host
    if args.port is not None:
        cfg.port = args.port
    if args.unix_socket:
        cfg.unix_socket = args.unix_socket
    if args.workspace:
        cfg.default_workspace = args.workspace
    if args.graphify_dir:
        cfg.graphify_dir = args.graphify_dir
    if args.provider:
        cfg.provider = args.provider
    if args.model:
        cfg.model = args.model
    if args.base_url:
        cfg.base_url = args.base_url
    if args.watch_interval is not None:
        cfg.watch_interval_sec = args.watch_interval
    if args.log_level:
        cfg.log_level = args.log_level.upper()

    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    run_server(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
