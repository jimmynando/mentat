"""Command-line entry point: `rss` opens the TUI; subcommands manage feeds."""

import argparse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rss", description="A terminal RSS reader.")
    return parser


def main(argv: list[str] | None = None) -> None:
    build_parser().parse_args(argv)
    print("rss-reader: not implemented yet")


if __name__ == "__main__":
    main()
