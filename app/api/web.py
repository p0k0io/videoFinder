"""Interfaz web mínima y servicio de originales por video_id."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from app.core import config
from app.services.catalog import catalog_store

router = APIRouter(tags=["web"])

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_VIDEO_ID_PATTERN = re.compile(r"^vid_\d{6,}$")
_BASE64_CHUNK_CHARS = 4 * 1024 * 1024


def _decoded_size(path: Path) -> int:
    length = path.stat().st_size
    if length == 0:
        return 0
    with open(path, "rb") as source:
        source.seek(max(0, length - 4))
        tail = source.read()
    padding = tail.count(b"=")
    return (length // 4) * 3 - padding


def _parse_range(
    header: str, size: int
) -> tuple[int, int] | None:
    if not header.startswith("bytes=") or size <= 0:
        return None
    spec = header[6:].strip()
    if not spec or "," in spec:
        return None
    try:
        if spec.startswith("-"):
            suffix = int(spec[1:])
            if suffix <= 0:
                return None
            start = max(0, size - suffix)
            end = size
        else:
            start_text, separator, end_text = spec.partition("-")
            if not separator or not start_text:
                return None
            start = int(start_text)
            end = int(end_text) + 1 if end_text else size
            if start < 0 or end <= start or start >= size:
                return None
            end = min(end, size)
    except ValueError:
        return None
    return start, end


def _iter_decoded_range(
    path: Path, start: int, end: int
) -> Iterator[bytes]:
    if end <= start:
        return
    char_start = (start // 3) * 4
    decoded_base = (start // 3) * 3
    skip = start - decoded_base
    remaining = end - start
    first = True
    with open(path, "rb") as source:
        source.seek(char_start)
        while remaining > 0:
            chunk = source.read(_BASE64_CHUNK_CHARS)
            if not chunk:
                break
            data = base64.b64decode(chunk)
            if first and skip:
                data = data[skip:]
                first = False
            if len(data) > remaining:
                data = data[:remaining]
            if data:
                remaining -= len(data)
                yield data


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        media_type="text/html; charset=utf-8",
    )


@router.get("/web/config")
async def web_config() -> dict[str, int]:
    return {"max_upload_bytes": int(config.MAX_FILE_SIZE_BYTES)}


@router.get("/media/videos/{video_id}")
async def media_video(
    video_id: str, request: Request
) -> StreamingResponse:
    if not _VIDEO_ID_PATTERN.fullmatch(video_id):
        raise HTTPException(status_code=404, detail="Vídeo no encontrado")
    record: dict[str, Any] | None = catalog_store.get_by_id(video_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Vídeo no encontrado")
    base64_path = config.VIDEOS_DIR / "base64" / f"{video_id}.b64"
    if not base64_path.is_file():
        raise HTTPException(status_code=404, detail="Vídeo no encontrado")

    size = _decoded_size(base64_path)
    range_header = request.headers.get("range")
    start, end = 0, size
    status_code = 200
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(size),
    }
    if range_header:
        parsed = _parse_range(range_header, size)
        if parsed is None:
            raise HTTPException(
                status_code=416,
                detail="Rango no satisfacible",
                headers={"Content-Range": f"bytes */{size}"},
            )
        start, end = parsed
        status_code = 206
        headers["Content-Length"] = str(end - start)
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"

    return StreamingResponse(
        _iter_decoded_range(base64_path, start, end),
        status_code=status_code,
        media_type="video/mp4",
        headers=headers,
    )
