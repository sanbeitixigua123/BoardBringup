"""Deterministic, read-only readers for JLCEDA Pro offline project formats.

``read_project`` is the extension contract consumed by ``boardbringup.cli``:
it dispatches ``.eprj3`` directories and their manifest files to
:class:`Eprj3Reader` and ``.eprj2`` /
SQLite project files to :class:`Eprj2Reader`.  Neither reader writes to the
source project, invokes ``lceda-pro`` or invents board primitives, so the
returned :class:`~boardbringup.ir.models.RawBoard` is always ``partial``.
"""

from __future__ import annotations

import stat
from pathlib import Path

from boardbringup.ir.models import BoardSelector, RawBoard

from .eprj2 import Eprj2Reader
from .eprj3 import Eprj3Reader

__all__ = ["Eprj2Reader", "Eprj3Reader", "read_project"]

_SQLITE_MAGIC = b"SQLite format 3\x00"
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _reject_link_or_reparse(path: Path) -> None:
    """Fail cleanly on missing paths, symlinks and Windows reparse points."""

    try:
        info = path.lstat()
    except FileNotFoundError as error:
        raise FileNotFoundError(f"Project path does not exist: {path}") from error
    attributes = getattr(info, "st_file_attributes", 0)
    if stat.S_ISLNK(info.st_mode) or (
        isinstance(attributes, int) and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
    ):
        raise ValueError("Refusing to follow a symlink or reparse point for an offline project")


def _has_sqlite_header(path: Path) -> bool:
    with path.open("rb") as stream:
        return stream.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC


def read_project(project: Path, selector: BoardSelector) -> RawBoard:
    """Read one offline JLCEDA Pro project without modifying it."""

    path = Path(project)
    _reject_link_or_reparse(path)
    if path.is_dir():
        return Eprj3Reader().read(path, selector)
    if not path.is_file():
        raise ValueError(
            "Unsupported offline project path; expected a .eprj3 directory, a .eprj2 file "
            "or a SQLite project database"
        )
    suffix = path.suffix.lower()
    if suffix == ".eprj3":
        _reject_link_or_reparse(path.parent)
        if (path.parent / "pcb").is_dir() or (path.parent / "sch").is_dir():
            return Eprj3Reader().read(path.parent, selector)
        raise ValueError("A .eprj3 project must be a directory, not a regular file")
    if suffix == ".eprj2" or _has_sqlite_header(path):
        return Eprj2Reader().read(path, selector)
    raise ValueError(
        "Unsupported offline project path; expected a .eprj3 directory, a .eprj2 file "
        "or a SQLite project database"
    )
