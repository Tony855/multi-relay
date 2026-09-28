"""WireGuard 流量转发中继。"""

from pathlib import Path

__version__ = (Path(__file__).parent.parent.parent / "VERSION").read_text().strip() \
    if (Path(__file__).parent.parent.parent / "VERSION").exists() \
    else "dev"

__all__ = ["__version__"]