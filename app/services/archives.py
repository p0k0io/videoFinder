import shutil
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import py7zr
import rarfile

from app.services.errors import InvalidVideoError

_COPY_CHUNK_SIZE = 1024 * 1024
_IGNORED_FILENAMES = {".DS_Store", "Thumbs.db"}


@dataclass
class ArchiveEntry:
    filename: str
    path: Path | None = None
    size: int | None = None
    status: str | None = None
    detail: str | None = None


def _entry_is_ignored_metadata(filename: str) -> bool:
    normalized = filename.replace("\\", "/")
    parts = normalized.split("/")
    basename = parts[-1]
    return (
        "__MACOSX" in parts
        or basename in _IGNORED_FILENAMES
        or basename.startswith("._")
    )


def _entry_is_safe(filename: str) -> bool:
    normalized = filename.replace("\\", "/")
    if not normalized:
        return False
    if normalized.startswith("/"):
        return False
    if len(normalized) >= 2 and normalized[1] == ":":
        return False
    path = PurePosixPath(normalized)
    if path.is_absolute():
        return False
    return ".." not in path.parts


def _precheck_entry(filename: str) -> ArchiveEntry | None:
    if _entry_is_ignored_metadata(filename):
        return ArchiveEntry(
            filename=filename,
            status="skipped",
            detail="Archivo de metadatos ignorado",
        )
    if not _entry_is_safe(filename):
        return ArchiveEntry(
            filename=filename,
            status="error",
            detail="Ruta de entrada no segura",
        )
    return None


def _copy_stream(source, target: Path) -> None:
    with open(target, "wb") as output_file:
        while True:
            chunk = source.read(_COPY_CHUNK_SIZE)
            if not chunk:
                break
            output_file.write(chunk)
        output_file.flush()


def detect_archive_format(archive_path: Path) -> str:
    try:
        with open(archive_path, "rb") as input_file:
            head = input_file.read(16)
    except OSError as exc:
        raise InvalidVideoError(f"No se pudo leer el archivo: {exc}") from exc

    if (
        head.startswith(b"PK\x03\x04")
        or head.startswith(b"PK\x05\x06")
        or head.startswith(b"PK\x07\x08")
    ):
        return "zip"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if (
        head.startswith(b"\x1f\x8b")
        or head.startswith(b"BZh")
        or head.startswith(b"\xfd7zXZ\x00")
        or (len(head) >= 262 and head[257:262] == b"ustar")
    ):
        return "tar"
    try:
        if tarfile.is_tarfile(archive_path):
            return "tar"
    except OSError:
        pass
    raise InvalidVideoError(
        "Formato de archivo no soportado. Usa ZIP, RAR, 7Z o TAR."
    )


def _extract_zip(archive_path: Path, extract_dir: Path) -> list[ArchiveEntry]:
    try:
        archive = zipfile.ZipFile(archive_path, "r")
    except zipfile.BadZipFile as exc:
        raise InvalidVideoError("El archivo no es un ZIP válido") from exc

    entries: list[ArchiveEntry] = []
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            filename = info.filename
            prechecked = _precheck_entry(filename)
            if prechecked is not None:
                entries.append(prechecked)
                continue
            if info.flag_bits & 0x1:
                entries.append(
                    ArchiveEntry(
                        filename=filename,
                        status="error",
                        detail="Entrada ZIP cifrada no soportada",
                    )
                )
                continue
            target = extract_dir / f"entry_{len(entries):06d}.bin"
            try:
                with archive.open(info) as source:
                    _copy_stream(source, target)
            except Exception as exc:
                target.unlink(missing_ok=True)
                entries.append(
                    ArchiveEntry(
                        filename=filename,
                        status="error",
                        detail=f"No se pudo extraer la entrada: {exc}",
                    )
                )
                continue
            entries.append(
                ArchiveEntry(
                    filename=filename,
                    path=target,
                    size=info.file_size,
                )
            )
    return entries


def _configure_rar_tool() -> None:
    tool = shutil.which("bsdtar")
    if not tool:
        tar_candidate = shutil.which("tar")
        if tar_candidate:
            try:
                completed = subprocess.run(
                    [tar_candidate, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                output = (completed.stdout or "") + (completed.stderr or "")
                if "bsdtar" in output.lower():
                    tool = tar_candidate
            except (OSError, subprocess.TimeoutExpired):
                pass
    if tool:
        rarfile.BSDTAR_TOOL = tool
    try:
        rarfile.tool_setup(force=True)
    except Exception:
        pass


def _extract_rar(archive_path: Path, extract_dir: Path) -> list[ArchiveEntry]:
    _configure_rar_tool()
    try:
        archive = rarfile.RarFile(archive_path, "r")
    except rarfile.Error as exc:
        raise InvalidVideoError(f"El archivo RAR no es válido: {exc}") from exc

    entries: list[ArchiveEntry] = []
    try:
        with archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                filename = info.filename
                prechecked = _precheck_entry(filename)
                if prechecked is not None:
                    entries.append(prechecked)
                    continue
                if getattr(info, "is_symlink", lambda: False)():
                    entries.append(
                        ArchiveEntry(
                            filename=filename,
                            status="skipped",
                            detail="Enlace simbólico ignorado",
                        )
                    )
                    continue
                if info.needs_password():
                    entries.append(
                        ArchiveEntry(
                            filename=filename,
                            status="error",
                            detail="Entrada RAR cifrada no soportada",
                        )
                    )
                    continue
                target = extract_dir / f"entry_{len(entries):06d}.bin"
                try:
                    with archive.open(info) as source:
                        _copy_stream(source, target)
                except Exception as exc:
                    target.unlink(missing_ok=True)
                    entries.append(
                        ArchiveEntry(
                            filename=filename,
                            status="error",
                            detail=f"No se pudo extraer la entrada RAR: {exc}",
                        )
                    )
                    continue
                entries.append(
                    ArchiveEntry(
                        filename=filename,
                        path=target,
                        size=info.file_size,
                    )
                )
    except rarfile.Error as exc:
        raise InvalidVideoError(f"No se pudo leer el archivo RAR: {exc}") from exc
    return entries


def _extract_tar(archive_path: Path, extract_dir: Path) -> list[ArchiveEntry]:
    try:
        archive = tarfile.open(archive_path, mode="r:*")
    except tarfile.TarError as exc:
        raise InvalidVideoError(
            f"El archivo TAR no es válido: {exc}"
        ) from exc

    entries: list[ArchiveEntry] = []
    try:
        with archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                if not member.isfile():
                    continue
                filename = member.name
                prechecked = _precheck_entry(filename)
                if prechecked is not None:
                    entries.append(prechecked)
                    continue
                target = extract_dir / f"entry_{len(entries):06d}.bin"
                try:
                    source = archive.extractfile(member)
                    if source is None:
                        raise OSError("No se pudo abrir el miembro TAR")
                    with source:
                        _copy_stream(source, target)
                except Exception as exc:
                    target.unlink(missing_ok=True)
                    entries.append(
                        ArchiveEntry(
                            filename=filename,
                            status="error",
                            detail=f"No se pudo extraer la entrada TAR: {exc}",
                        )
                    )
                    continue
                entries.append(
                    ArchiveEntry(
                        filename=filename,
                        path=target,
                        size=member.size,
                    )
                )
    except tarfile.TarError as exc:
        raise InvalidVideoError(
            f"No se pudo leer el archivo TAR: {exc}"
        ) from exc
    return entries


def _extract_7z(archive_path: Path, extract_dir: Path) -> list[ArchiveEntry]:
    try:
        archive = py7zr.SevenZipFile(archive_path, mode="r")
    except py7zr.exceptions.PasswordRequired as exc:
        raise InvalidVideoError(
            "El archivo 7Z está protegido con contraseña"
        ) from exc
    except (py7zr.exceptions.ArchiveError, OSError, ValueError) as exc:
        raise InvalidVideoError(f"El archivo 7Z no es válido: {exc}") from exc

    entries: list[ArchiveEntry] = []
    safe_targets: dict[str, ArchiveEntry] = {}
    try:
        with archive:
            try:
                infos = archive.list()
            except py7zr.exceptions.PasswordRequired as exc:
                raise InvalidVideoError(
                    "El archivo 7Z está protegido con contraseña"
                ) from exc
            for info in infos:
                if info.is_directory:
                    continue
                filename = info.filename
                prechecked = _precheck_entry(filename)
                if prechecked is not None:
                    entries.append(prechecked)
                    continue
                if not info.is_file or info.is_symlink:
                    entries.append(
                        ArchiveEntry(
                            filename=filename,
                            status="skipped",
                            detail="Entrada 7Z no regular ignorada",
                        )
                    )
                    continue
                entry = ArchiveEntry(
                    filename=filename,
                    size=getattr(info, "uncompressed", None),
                )
                entries.append(entry)
                safe_targets[filename] = entry

            if safe_targets:
                try:
                    archive.extract(
                        path=extract_dir, targets=list(safe_targets.keys())
                    )
                except py7zr.exceptions.PasswordRequired as exc:
                    raise InvalidVideoError(
                        "El archivo 7Z está protegido con contraseña"
                    ) from exc
                except (
                    py7zr.exceptions.ArchiveError,
                    OSError,
                    ValueError,
                ) as exc:
                    raise InvalidVideoError(
                        f"No se pudo extraer el archivo 7Z: {exc}"
                    ) from exc
    except InvalidVideoError:
        raise
    except py7zr.exceptions.ArchiveError as exc:
        raise InvalidVideoError(
            f"No se pudo leer el archivo 7Z: {exc}"
        ) from exc

    extract_root = extract_dir.resolve()
    for filename, entry in safe_targets.items():
        normalized = PurePosixPath(filename.replace("\\", "/"))
        candidate = extract_dir.joinpath(*normalized.parts)
        try:
            resolved = candidate.resolve()
            valid_path = (
                resolved.is_relative_to(extract_root)
                and candidate.is_file()
            )
        except OSError:
            valid_path = False
        if valid_path:
            entry.path = candidate
        else:
            entry.status = "error"
            entry.detail = "No se pudo extraer la entrada 7Z"
    return entries


def extract_archive(archive_path: Path, extract_dir: Path) -> list[ArchiveEntry]:
    extract_dir.mkdir(parents=True, exist_ok=True)
    archive_format = detect_archive_format(archive_path)
    if archive_format == "zip":
        return _extract_zip(archive_path, extract_dir)
    if archive_format == "rar":
        return _extract_rar(archive_path, extract_dir)
    if archive_format == "7z":
        return _extract_7z(archive_path, extract_dir)
    if archive_format == "tar":
        return _extract_tar(archive_path, extract_dir)
    raise InvalidVideoError("Formato de archivo no soportado")
