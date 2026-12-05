"""Compatibility entry point for the standalone AutoDojo setup."""
from __future__ import annotations

from bootstrap import install_autodojo


def main() -> None:
    install_autodojo(piguard=True)


if __name__ == "__main__":
    main()
