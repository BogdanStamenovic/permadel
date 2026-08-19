"""permadel: permanently delete files and folders by overwriting them before unlinking."""

from __future__ import annotations

__version__ = "0.1.0"

from .cli import main
from .wipe import (
    DEFAULT_PASSES,
    PermadelError,
    is_protected,
    overwrite_file,
    overwrite_tree,
    shred_file,
    shred_path,
    shred_tree,
)

__all__ = [
    "DEFAULT_PASSES",
    "PermadelError",
    "__version__",
    "is_protected",
    "main",
    "overwrite_file",
    "overwrite_tree",
    "shred_file",
    "shred_path",
    "shred_tree",
]
