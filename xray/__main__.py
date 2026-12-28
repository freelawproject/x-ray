"""CLI for X-Ray."""

import asyncio

from . import cli


def main() -> None:
    """Run the X-Ray CLI."""
    asyncio.run(cli())


if __name__ == "__main__":
    main()
