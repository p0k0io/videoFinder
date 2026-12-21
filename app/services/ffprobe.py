import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.core import config
from app.services.errors import InvalidVideoError, UnsupportedMediaError


class FFprobeError(Exception):
    """FFprobe no pudo analizar el archivo."""


@dataclass(frozen=True)
class VideoMetadata:
    duration_seconds: float
    width: int
    height: int
    original_fps: float
    fps_mode: str
    codec: str
    container: str


def _parse_rate(value: str | None) -> float | None:
    if not value or value in {"0/0", "N/A"}:
        return None
    try:
        if "/" in value:
            numerator, denominator = value.split("/", 1)
            num = float(numerator)
            den = float(denominator)
            if den == 0:
                return None
            return num / den
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_positive_float(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return number


def probe_video(path: Path) -> VideoMetadata:
    command = [
        config.FFPROBE_BIN,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=config.FFPROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FFprobeError(f"No se pudo ejecutar FFprobe: {exc}") from exc

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        raise FFprobeError(stderr or "FFprobe no pudo analizar el archivo")

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise FFprobeError("FFprobe devolvió una salida inválida") from exc

    streams = payload.get("streams") or []
    format_info = payload.get("format") or {}

    video_streams = [
        stream
        for stream in streams
        if stream.get("codec_type") == "video"
        and not (stream.get("disposition") or {}).get("attached_pic")
    ]
    if not video_streams:
        raise InvalidVideoError("El archivo no contiene una pista de vídeo válida")

    stream = video_streams[0]

    duration = _parse_positive_float(format_info.get("duration"))
    if duration is None:
        duration = _parse_positive_float(stream.get("duration"))
    if duration is None:
        raise InvalidVideoError("La duración del vídeo no es válida")

    try:
        width = int(stream.get("width") or 0)
        height = int(stream.get("height") or 0)
    except (TypeError, ValueError):
        width = 0
        height = 0
    if width <= 0 or height <= 0:
        raise InvalidVideoError("La resolución del vídeo no es válida")

    codec = str(stream.get("codec_name") or "").lower()
    format_name = str(format_info.get("format_name") or "").lower()
    format_tokens = {token.strip() for token in format_name.split(",") if token.strip()}

    if not (format_tokens & config.ALLOWED_FORMAT_TOKENS):
        raise UnsupportedMediaError(
            f"Formato no soportado: {format_name or 'desconocido'}"
        )
    if codec not in config.ALLOWED_CODECS:
        raise UnsupportedMediaError(f"Códec no soportado: {codec or 'desconocido'}")

    r_rate = _parse_rate(stream.get("r_frame_rate"))
    avg_rate = _parse_rate(stream.get("avg_frame_rate"))
    original_fps = avg_rate if avg_rate and avg_rate > 0 else r_rate
    if original_fps is None:
        original_fps = 0.0

    if r_rate and avg_rate and r_rate > 0 and avg_rate > 0:
        relative_difference = abs(avg_rate - r_rate) / r_rate
        fps_mode = "CFR" if relative_difference <= 0.01 else "VFR"
    else:
        fps_mode = "UNKNOWN"

    return VideoMetadata(
        duration_seconds=duration,
        width=width,
        height=height,
        original_fps=float(original_fps),
        fps_mode=fps_mode,
        codec=codec,
        container=format_name,
    )
