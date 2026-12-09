import argparse
from pathlib import Path
import sys

from athena.desktop.services.agent_service import AgentService
from athena.engine.stdio_server import EngineServer


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for the headless Athena NDJSON engine."""
    parser = argparse.ArgumentParser(
        prog="athena-engine",
        description="Run the headless Athena AI & sandbox NDJSON engine over stdio.",
    )
    parser.add_argument(
        "--workspace",
        default="athena_workspace",
        help="Base workspace directory containing projects/ (default: athena_workspace).",
    )
    parser.add_argument(
        "--no-ready",
        action="store_true",
        help="Suppress the initial ready handshake frame.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point that keeps stdout reserved strictly for NDJSON protocol frames."""
    args = build_arg_parser().parse_args(argv)
    protocol_out = sys.stdout
    # Redirect stray library prints to stderr so stdout carries valid NDJSON only.
    sys.stdout = sys.stderr

    service = AgentService(workspace_base_dir=Path(args.workspace))
    server = EngineServer(
        service,
        input_stream=sys.stdin,
        output_stream=protocol_out,
        emit_ready=not args.no_ready,
    )
    return server.serve()


if __name__ == "__main__":
    raise SystemExit(main())
