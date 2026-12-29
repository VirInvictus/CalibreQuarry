"""Reading a stream in bounded chunks and hashing it. Read-safe: every tier may
import this (#508)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import IO

CHUNK_BYTES = 1024 * 1024


def feed(stream: IO[bytes], *sinks: Callable[[bytes], object]) -> int:
    """Pass a whole stream to each sink, chunk by chunk; returns its size."""
    size = 0
    while chunk := stream.read(CHUNK_BYTES):
        size += len(chunk)
        for sink in sinks:
            sink(chunk)
    return size


def sha256_stream(stream: IO[bytes], *sinks: Callable[[bytes], object]) -> str:
    """The SHA-256 of a stream, optionally handing its bytes to ``sinks`` too."""
    digest = hashlib.sha256()
    feed(stream, digest.update, *sinks)
    return digest.hexdigest()


def sha256_file(path: str | Path) -> str:
    with open(path, "rb") as stream:
        return sha256_stream(stream)
