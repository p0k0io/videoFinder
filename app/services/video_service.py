import base64
from pathlib import Path

from app.core.config import TEMPORARY_DIR, VIDEOS_DIR, ensure_directories


def save_received_video(filename: str, content: bytes) -> Path:
    ensure_directories()
    safe_name = Path(filename).name
    destination = TEMPORARY_DIR / safe_name
    destination.write_bytes(content)
    return destination


def encode_base64(content: bytes) -> str:
    return base64.b64encode(content).decode("utf-8")


def list_received_videos() -> list[dict]:
    ensure_directories()
    return [
        {"filename": path.name, "size": path.stat().st_size}
        for path in sorted(TEMPORARY_DIR.iterdir())
        if path.is_file() and path.name != ".gitkeep"
    ]


def list_processed_videos() -> list[dict]:
    ensure_directories()
    return [
        {"filename": path.name, "size": path.stat().st_size}
        for path in sorted(VIDEOS_DIR.iterdir())
        if path.is_file() and path.name != ".gitkeep"
    ]
