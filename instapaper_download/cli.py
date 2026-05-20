"""Command line interface for instapaper-download."""

from __future__ import annotations

import argparse
from pathlib import Path

from instapaper_download.processor import InstapaperProcessor


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="instapaper-download",
        description="Download Instapaper articles, clean HTML, and convert to Markdown.",
    )
    parser.add_argument(
        "command",
        choices=("all", "download", "process"),
        nargs="?",
        default="all",
        help="Task to run. Default: all.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("articles"),
        help="Directory where HTML and Markdown files are stored.",
    )
    parser.add_argument("--username", help="Instapaper username. Defaults to INSTAPAPER_USERNAME.")
    parser.add_argument("--password", help="Instapaper password. Defaults to INSTAPAPER_PASSWORD.")
    parser.add_argument(
        "--registry-path",
        type=Path,
        help="Path to the downloaded article registry. Defaults to OUTPUT_DIR/.instapaper_downloads.txt.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    processor = InstapaperProcessor(
        args.output_dir,
        username=args.username,
        password=args.password,
        registry_path=args.registry_path,
    )

    if args.command == "download":
        downloaded = processor.run(download=True, process=False)
        print(f"Downloaded {len(downloaded)} article(s)")
    elif args.command == "process":
        converted = processor.process_existing_html()
        print(f"Converted {len(converted)} article(s)")
    else:
        downloaded = processor.run(download=True, process=True)
        print(f"Downloaded {len(downloaded)} article(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
