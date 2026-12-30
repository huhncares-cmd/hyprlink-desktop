"""Files from the phone in pieces: of any size, and continued after a broken connection.

The phone gives every file a random id. What has arrived is kept in a hidden file next to its final
place, and the phone asks for its size before it sends the rest.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from collections.abc import Iterable
from pathlib import Path

from .. import config
from .files import claim_incoming_name

_UPLOAD_ID_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")
_KEEP_PARTS_S = 3 * 86400
_KEEP_FREE = 512 * 1024 * 1024  # a full home partition breaks more than one upload


# If the answer to the last piece gets lost, the phone asks again and must not send the file twice.
_FINISHED: dict[Path, Path] = {}


class NoSpace(OSError):
    pass


def valid_upload(upload_id: str, size: str) -> bool:
    return bool(_UPLOAD_ID_RE.fullmatch(upload_id) and re.fullmatch(r"\d{1,15}", size))


def _part(device_id: str, upload_id: str, size: int) -> Path:
    """The size is part of the name: a file that was changed in the meantime starts from the beginning."""
    key = hashlib.sha256(f"{device_id}\0{upload_id}\0{size}".encode()).hexdigest()[:32]
    return config.shared_dir() / f".hyprlink-{key}.part"


def _remove_old_parts(folder: Path) -> None:
    for old in folder.glob(".hyprlink-*.part"):
        try:
            if time.time() - old.stat().st_mtime > _KEEP_PARTS_S:
                old.unlink()
        except OSError:
            pass


def finished_upload(device_id: str, upload_id: str, size: int) -> Path | None:
    return _FINISHED.get(_part(device_id, upload_id, size))


def upload_offset(device_id: str, upload_id: str, size: int) -> int:
    """How much of the file is already here. Raises NoSpace if the rest does not fit."""
    part = _part(device_id, upload_id, size)
    part.parent.mkdir(parents=True, exist_ok=True)
    _remove_old_parts(part.parent)
    try:
        have = part.lstat().st_size
    except OSError:
        have = 0
    if size - have > shutil.disk_usage(part.parent).free - _KEEP_FREE:
        raise NoSpace
    return have


def receive_upload(device_id: str, upload_id: str, size: int, offset: int, chunks: Iterable[bytes], name: str) -> Path | None:
    """Writes the pieces from `offset` on. The finished file, or None if something is still missing."""
    part = _part(device_id, upload_id, size)
    part.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        if not 0 <= offset <= min(os.fstat(fd).st_size, size):
            return None
        # Always at an explicit place: a connection that is slowly dying may still write the same bytes.
        for chunk in chunks:
            view = memoryview(chunk)[: size - offset]
            while view:
                written = os.pwrite(fd, view, offset)
                offset += written
                view = view[written:]
        if offset < size:
            return None
        os.fsync(fd)
    finally:
        os.close(fd)
    dest = claim_incoming_name(name)
    os.replace(part, dest)
    _FINISHED[part] = dest
    while len(_FINISHED) > 200:
        _FINISHED.pop(next(iter(_FINISHED)))
    return dest
