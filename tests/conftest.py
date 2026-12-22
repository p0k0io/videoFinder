import pytest

from app.core import config


@pytest.fixture
def isolated_storage(tmp_path, monkeypatch):
    base = tmp_path
    data = base / "data"
    dirs = {
        "videos": data / "videos",
        "fingerprints": data / "fingerprints",
        "phash_fingerprints": data / "fingerprints" / "phash",
        "blockhash_fingerprints": data / "fingerprints" / "blockhash",
        "manifests": data / "manifests",
        "partitions": data / "partitions",
        "phash_partitions": data / "partitions" / "phash",
        "blockhash_partitions": data / "partitions" / "blockhash",
        "indexes": data / "indexes",
        "jobs": data / "jobs",
        "temporary": data / "temporary",
        "backups": data / "backups",
        "backups_partitions": data / "backups" / "partitions",
        "backups_partitions_phash": data / "backups" / "partitions" / "phash",
        "backups_partitions_blockhash": data
        / "backups"
        / "partitions"
        / "blockhash",
        "backups_partitions_indexes": data
        / "backups"
        / "partitions"
        / "indexes",
    }
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(config, "BASE_DIR", base)
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "VIDEOS_DIR", dirs["videos"])
    monkeypatch.setattr(config, "FINGERPRINTS_DIR", dirs["fingerprints"])
    monkeypatch.setattr(
        config, "PHASH_FINGERPRINTS_DIR", dirs["phash_fingerprints"]
    )
    monkeypatch.setattr(
        config,
        "BLOCKHASH_FINGERPRINTS_DIR",
        dirs["blockhash_fingerprints"],
    )
    monkeypatch.setattr(config, "MANIFESTS_DIR", dirs["manifests"])
    monkeypatch.setattr(config, "PARTITIONS_DIR", dirs["partitions"])
    monkeypatch.setattr(
        config, "PHASH_PARTITIONS_DIR", dirs["phash_partitions"]
    )
    monkeypatch.setattr(
        config, "BLOCKHASH_PARTITIONS_DIR", dirs["blockhash_partitions"]
    )
    monkeypatch.setattr(config, "INDEXES_DIR", dirs["indexes"])
    monkeypatch.setattr(config, "JOBS_DIR", dirs["jobs"])
    monkeypatch.setattr(config, "TEMPORARY_DIR", dirs["temporary"])
    monkeypatch.setattr(config, "BACKUPS_DIR", dirs["backups"])
    monkeypatch.setattr(
        config, "BACKUPS_PARTITIONS_DIR", dirs["backups_partitions"]
    )
    monkeypatch.setattr(
        config,
        "BACKUPS_PARTITIONS_PHASH_DIR",
        dirs["backups_partitions_phash"],
    )
    monkeypatch.setattr(
        config,
        "BACKUPS_PARTITIONS_BLOCKHASH_DIR",
        dirs["backups_partitions_blockhash"],
    )
    monkeypatch.setattr(
        config,
        "BACKUPS_PARTITIONS_INDEXES_DIR",
        dirs["backups_partitions_indexes"],
    )
    monkeypatch.setattr(config, "MAX_FILE_SIZE_BYTES", 0)
    monkeypatch.setattr(config, "PARTITION_MAX_RECORDS", 10000)
    return dirs
