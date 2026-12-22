from pydantic import BaseModel


class StatsResponse(BaseModel):
    videos_total: int
    phash_entries: int
    blockhash_entries: int
    partitions_total: int
    partitions_open: int
    partitions_sealed: int
    partition_records: int
    index_type: str | None = None
    index_partitions_revision: int | None = None
    jobs_total: int
    scoring_version: str
    storage_bytes: dict[str, int]
