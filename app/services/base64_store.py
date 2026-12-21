import base64
import os
import uuid
from pathlib import Path

from app.core import config

BASE64_CHUNK_SIZE = 1024 * 1024


def save_video_base64(video_id: str, source_path: Path) -> Path:
    """Guarda el vídeo en Base64 estándar (sin prefijo data URI ni saltos de línea)."""
    base64_dir = config.VIDEOS_DIR / "base64"
    base64_dir.mkdir(parents=True, exist_ok=True)
    destination = base64_dir / f"{video_id}.b64"
    if destination.exists():
        raise FileExistsError(f"Ya existe el Base64 del vídeo {video_id}")

    tmp_path = destination.with_name(
        f".{destination.name}.{uuid.uuid4().hex}.tmp"
    )
    try:
        with open(source_path, "rb") as source_file, open(tmp_path, "wb") as output_file:
            pending = b""
            while True:
                chunk = source_file.read(BASE64_CHUNK_SIZE)
                if not chunk:
                    break
                data = pending + chunk
                usable_length = len(data) - (len(data) % 3)
                if usable_length:
                    output_file.write(base64.b64encode(data[:usable_length]))
                pending = data[usable_length:]
            if pending:
                output_file.write(base64.b64encode(pending))
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return destination


def relative_path_for_catalog(path: Path) -> str:
    try:
        return path.relative_to(config.BASE_DIR).as_posix()
    except ValueError:
        return path.as_posix()
