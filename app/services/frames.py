import os
import re
import struct
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core import config
from app.services.errors import (
    FrameExtractionError,
    FramesAlreadyExistError,
    InvalidSamplingProfileError,
)

_MANIFEST_HEADER = struct.Struct(">8sQ")
_MANIFEST_RECORD = struct.Struct(">Id")
_MANIFEST_MAGIC = b"VFFRM001"
_SHOWINFO_PTS_RE = re.compile(r"pts_time:\s*([^\s]+)")


@dataclass(frozen=True)
class FrameSample:
    frame_index: int
    filename: str
    pts_seconds: float
    path: Path


def validate_video_id(video_id: str) -> None:
    if (
        not video_id
        or video_id in {".", ".."}
        or "/" in video_id
        or "\\" in video_id
        or "\0" in video_id
    ):
        raise ValueError("video_id no válido")


def _resolve_profile(profile: str | None) -> tuple[str, float]:
    selected = (profile or config.SAMPLING_DEFAULT_PROFILE).strip().lower()
    if selected not in config.SAMPLING_PROFILES:
        raise InvalidSamplingProfileError(
            f"Perfil de muestreo no válido: {profile}"
        )
    return selected, config.SAMPLING_PROFILES[selected]


def _parse_showinfo_pts(stderr: str) -> list[float]:
    timestamps: list[float] = []
    for line in stderr.splitlines():
        if "Parsed_showinfo" not in line:
            continue
        match = _SHOWINFO_PTS_RE.search(line)
        if not match:
            continue
        try:
            timestamps.append(float(match.group(1)))
        except ValueError:
            continue
    return timestamps


def _write_manifest(manifest_path: Path, samples: list[FrameSample]) -> None:
    tmp_path = manifest_path.with_name(
        f".{manifest_path.name}.{uuid.uuid4().hex}.tmp"
    )
    try:
        with open(tmp_path, "wb") as manifest_file:
            manifest_file.write(_MANIFEST_HEADER.pack(_MANIFEST_MAGIC, len(samples)))
            for sample in samples:
                manifest_file.write(
                    _MANIFEST_RECORD.pack(sample.frame_index, sample.pts_seconds)
                )
            manifest_file.flush()
            os.fsync(manifest_file.fileno())
        os.replace(tmp_path, manifest_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def frames_directory(video_id: str) -> Path:
    validate_video_id(video_id)
    return config.TEMPORARY_DIR / config.FRAMES_DIRNAME / video_id


def extract_frames(
    video_path: Path,
    video_id: str,
    profile: str | None = None,
) -> list[FrameSample]:
    """Extrae fotogramas muestreados por PTS reales y guarda un manifiesto binario."""
    validate_video_id(video_id)
    _, frequency_hz = _resolve_profile(profile)

    video_path = Path(video_path)
    if not video_path.is_file():
        raise FrameExtractionError(f"El vídeo no existe: {video_path}")

    target_dir = frames_directory(video_id)
    try:
        target_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise FramesAlreadyExistError(
            f"Ya existen fotogramas para el vídeo {video_id}"
        ) from exc

    output_pattern = target_dir / "frame_%06d.jpg"
    frequency = f"{frequency_hz:g}"
    select_filter = (
        "select='isnan(prev_selected_t)+"
        f"gt(floor(t*{frequency})\\,floor(prev_selected_t*{frequency}))'"
    )
    video_filter = (
        f"{select_filter},showinfo,"
        "scale=in_color_matrix=auto:out_color_matrix=bt709:out_range=full,"
        "format=yuvj420p"
    )
    command = [
        config.FFMPEG_BIN,
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",
        "-autorotate",
        "-i",
        str(video_path),
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-dn",
        "-vf",
        video_filter,
        "-fps_mode",
        "passthrough",
        "-q:v",
        "2",
        "-start_number",
        "0",
        str(output_pattern),
    ]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=config.FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FrameExtractionError(f"No se pudo ejecutar FFmpeg: {exc}") from exc

    if completed.returncode != 0:
        stderr_tail = (completed.stderr or "").strip()[-500:]
        raise FrameExtractionError(
            f"FFmpeg no pudo extraer fotogramas: {stderr_tail}"
        )

    timestamps = _parse_showinfo_pts(completed.stderr or "")
    frame_files = sorted(target_dir.glob("frame_*.jpg"))
    if not timestamps or len(timestamps) != len(frame_files):
        raise FrameExtractionError(
            "La extracción no produjo fotogramas o el manifiesto no coincide"
        )

    samples = [
        FrameSample(
            frame_index=index,
            filename=frame_files[index].name,
            pts_seconds=float(timestamps[index]),
            path=frame_files[index],
        )
        for index in range(len(timestamps))
    ]
    _write_manifest(target_dir / config.FRAMES_MANIFEST_FILENAME, samples)
    return samples


def read_frames_manifest(video_id: str) -> list[FrameSample]:
    """Lee el manifiesto binario de fotogramas de un video_id."""
    target_dir = frames_directory(video_id)
    manifest_path = target_dir / config.FRAMES_MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)

    data = manifest_path.read_bytes()
    if len(data) < _MANIFEST_HEADER.size:
        raise ValueError("Manifiesto de fotogramas inválido")
    magic, count = _MANIFEST_HEADER.unpack_from(data, 0)
    if magic != _MANIFEST_MAGIC:
        raise ValueError("Manifiesto de fotogramas inválido")
    expected_size = _MANIFEST_HEADER.size + count * _MANIFEST_RECORD.size
    if len(data) != expected_size:
        raise ValueError("Manifiesto de fotogramas inválido")

    samples: list[FrameSample] = []
    offset = _MANIFEST_HEADER.size
    for _ in range(count):
        frame_index, pts_seconds = _MANIFEST_RECORD.unpack_from(data, offset)
        offset += _MANIFEST_RECORD.size
        filename = f"frame_{frame_index:06d}.jpg"
        samples.append(
            FrameSample(
                frame_index=frame_index,
                filename=filename,
                pts_seconds=float(pts_seconds),
                path=target_dir / filename,
            )
        )
    return samples
