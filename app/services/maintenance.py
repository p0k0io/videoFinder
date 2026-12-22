import os
from pathlib import Path

from filelock import FileLock

from app.core import config
from app.services.catalog import CatalogStore
from app.services.partitions import reset_partition_store

KEEP_FILES = {
    ".gitkeep",
    config.PARTITION_LOCK_FILENAME,
    config.INDEX_LOCK_FILENAME,
    config.JOBS_LOCK_FILENAME,
}


def _clean_data_directory(data_dir: Path) -> tuple[int, int]:
    deleted_files = 0
    deleted_directories = 0
    if not data_dir.is_dir():
        return deleted_files, deleted_directories

    for child in list(data_dir.iterdir()):
        if child.is_file():
            if child.name in KEEP_FILES:
                continue
            child.unlink(missing_ok=True)
            deleted_files += 1
        elif child.is_dir():
            for root, dirs, files in os.walk(child, topdown=False):
                root_path = Path(root)
                for filename in files:
                    path = root_path / filename
                    if path.name in KEEP_FILES:
                        continue
                    path.unlink(missing_ok=True)
                    deleted_files += 1
                for dirname in dirs:
                    directory = root_path / dirname
                    if directory.is_dir() and not any(directory.iterdir()):
                        directory.rmdir()
                        deleted_directories += 1
            if child.is_dir() and not any(child.iterdir()):
                child.rmdir()
                deleted_directories += 1

    return deleted_files, deleted_directories


def clear_all_data(catalog: CatalogStore | None = None) -> dict[str, int | str]:
    """Elimina todos los datos guardados bajo data/ conservando la estructura base."""
    config.ensure_directories()
    lock_path = config.INDEXES_DIR / config.PARTITION_LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_path), timeout=120)
    with lock:
        deleted_files, deleted_directories = _clean_data_directory(config.DATA_DIR)
        if catalog is not None:
            catalog.reset()
        reset_partition_store()
        config.ensure_directories()
    return {
        "status": "cleared",
        "deleted_files": deleted_files,
        "deleted_directories": deleted_directories,
    }
