"""CLI entrypoint for launching the DataVeric MCP Server over STDIO."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .config import DEFAULT_MAX_FILE_MB, build_config
from .server import create_mcp_server


def configure_stderr_logging() -> None:
    """Direct all logs and Python warnings to stderr so stdout stays pure JSON-RPC."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stderr,
        force=True,
    )
    logging.captureWarnings(True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line options for the local DataVeric MCP Server."""
    parser = argparse.ArgumentParser(
        prog="dataveric-mcp",
        description="Run the standalone DataVeric Data Quality MCP Server (STDIO transport).",
    )
    parser.add_argument(
        "--allowed-dir",
        action="append",
        dest="allowed_dirs",
        default=[],
        help="Directory path allowed for read-only dataset access (repeatable).",
    )
    parser.add_argument(
        "--max-file-mb",
        type=float,
        default=None,
        help=f"Maximum allowed dataset file size in MB (default: {DEFAULT_MAX_FILE_MB}).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Configure logging, build server settings, and start STDIO transport."""
    configure_stderr_logging()
    args = parse_args(argv)

    config = build_config(
        allowed_dirs=args.allowed_dirs,
        max_file_mb=args.max_file_mb,
    )
    logger = logging.getLogger("dataveric.mcp")
    if not config.allowed_dirs:
        logger.warning(
            "No allowed directories configured; all file access will be denied until "
            "--allowed-dir or DATAVERIC_MCP_ALLOWED_DIRS is set."
        )
    else:
        logger.info(
            "Starting DataVeric MCP Server v%s with %d allowed dir(s), max_file_mb=%s",
            __version__,
            len(config.allowed_dirs),
            config.max_file_mb,
        )

    server = create_mcp_server(config)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
