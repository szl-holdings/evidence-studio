from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from .service import load_snapshot, write_snapshot
from .collectors import collect_github_org, collect_huggingface_org, load_cloudflare_export
from .models import Snapshot


def main() -> None:
    parser = argparse.ArgumentParser(prog="szl-observatory")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("runtime-check", help="observe public deployment, pool and meter evidence")
    serve = sub.add_parser("serve", help="run the FastAPI service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    export = sub.add_parser("export", help="write a validated snapshot JSON")
    export.add_argument("path", type=Path)
    collect = sub.add_parser("collect", help="collect GitHub/Hugging Face and an operator Cloudflare export")
    collect.add_argument("path", type=Path)
    collect.add_argument("--cloudflare-export", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "runtime-check":
        from .runtime_check import run_check
        raise SystemExit(run_check())
    if args.command == "serve":
        uvicorn.run("szl_observatory.api:app", host=args.host, port=args.port, reload=False)
        return

    # Avoid provider requests when a destination is already occupied. Only
    # write_snapshot's atomic create decides a race after this early check.
    if args.path.exists() or args.path.is_symlink():
        parser.error("destination already exists, choose a new snapshot path")
    if args.command == "export":
        snapshot = load_snapshot()
    else:
        try:
            edge = load_cloudflare_export(args.cloudflare_export)
        except ValueError:
            parser.error("invalid Cloudflare export, expected unique count fields or nulls")
        snapshot = Snapshot(
            metrics=collect_github_org() + collect_huggingface_org() + edge,
            provenance=["https://github.com/szl-holdings", "https://huggingface.co/SZLHOLDINGS",
                        "https://dash.cloudflare.com/"],
        )
    try:
        write_snapshot(args.path, snapshot)
    except FileExistsError:
        parser.error("destination already exists, choose a new snapshot path")


if __name__ == "__main__":
    main()
