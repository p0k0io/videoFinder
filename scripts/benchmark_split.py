"""Divide el benchmark por video original en grupos ajuste/prueba (semilla fija)."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

SEED = 20261227
BENCHMARK_DIRS = (
    "cutted",
    "overlapped",
    "singles",
    "transformed",
    "hard_mix",
    "negatives",
    "composed",
)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BENCHMARK_DATA = Path(r"D:\proyectos\benchmark_data")
DEFAULT_OUTPUT = PROJECT_ROOT / "config" / "benchmark_split.json"


def _read_manifest(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def build_split(benchmark_data: Path, seed: int) -> dict:
    originals_dir = benchmark_data / "original"
    originals = sorted(
        path.name[: -len("_orig.mp4")]
        for path in originals_dir.glob("*_orig.mp4")
    )
    if len(originals) != 100:
        raise ValueError(f"Se esperaban 100 originales, hay {len(originals)}")

    manifests = {
        name: _read_manifest(benchmark_data / name / "manifest.jsonl")
        for name in BENCHMARK_DIRS
    }

    reserved = sorted(
        {
            source_id
            for row in manifests["negatives"]
            for source_id in row.get("index_excludes", [])
        }
    )
    if len(reserved) != 20:
        raise ValueError(
            f"Se esperaban 20 originales reservados, hay {len(reserved)}"
        )
    missing_reserved = set(reserved) - set(originals)
    if missing_reserved:
        raise ValueError(f"Reservados desconocidos: {sorted(missing_reserved)}")

    indexed = sorted(set(originals) - set(reserved))
    rng = random.Random(seed)
    rng.shuffle(reserved)
    rng.shuffle(indexed)

    groups = {
        "ajuste": {
            "indexed_originals": sorted(indexed[:40]),
            "held_out_originals": sorted(reserved[:10]),
        },
        "prueba": {
            "indexed_originals": sorted(indexed[40:]),
            "held_out_originals": sorted(reserved[10:]),
        },
    }
    original_group: dict[str, str] = {}
    indexed_group: dict[str, str] = {}
    for group_name, members in groups.items():
        for source_id in members["indexed_originals"]:
            original_group[source_id] = group_name
            indexed_group[source_id] = group_name
        for source_id in members["held_out_originals"]:
            original_group[source_id] = group_name

    queries: dict[str, list[dict]] = {"ajuste": [], "prueba": [], "aparte": []}
    composed_apart: list[dict] = []

    for benchmark in BENCHMARK_DIRS:
        for row in manifests[benchmark]:
            expected_sources = sorted(
                {
                    match["source_id"]
                    for match in row.get("expected_matches", [])
                }
            )
            base = {
                "id": row["id"],
                "benchmark": benchmark,
                "file": row["file"],
                "filename": row["filename"],
                "source_id": row.get("source_id"),
                "expected_sources": expected_sources,
                "negative": bool(row.get("negative", False)),
                "transformations": row.get("transformations", []),
                "bucket": (row.get("params") or {}).get("bucket"),
                "recipe": (row.get("params") or {}).get("recipe"),
            }
            if benchmark == "composed":
                if all(source in indexed_group for source in expected_sources):
                    target_groups = {
                        indexed_group[source] for source in expected_sources
                    }
                    if len(target_groups) == 1:
                        target = next(iter(target_groups))
                        base["assignment"] = "group"
                        queries[target].append(base)
                        continue
                    reason = "mixed_groups"
                else:
                    reasons = []
                    if any(
                        source not in indexed_group for source in expected_sources
                    ):
                        reasons.append("uses_unindexed")
                    if len(
                        {
                            indexed_group[source]
                            for source in expected_sources
                            if source in indexed_group
                        }
                    ) > 1:
                        reasons.append("mixed_groups")
                    reason = "+".join(reasons) if reasons else "unassigned"
                base["assignment"] = "aparte"
                base["reason"] = reason
                queries["aparte"].append(base)
                composed_apart.append(base)
                continue

            source_id = row.get("source_id")
            if benchmark == "negatives":
                if source_id not in original_group:
                    base["assignment"] = "aparte"
                    base["reason"] = "unknown_source"
                    queries["aparte"].append(base)
                    continue
                target = original_group[source_id]
                base["assignment"] = "held_out"
                queries[target].append(base)
                continue

            if source_id in indexed_group:
                target = indexed_group[source_id]
                base["assignment"] = "group"
                queries[target].append(base)
            else:
                base["assignment"] = "aparte"
                base["reason"] = "uses_unindexed"
                queries["aparte"].append(base)

    for group_name in ("ajuste", "prueba"):
        held_out = set(groups[group_name]["held_out_originals"])
        for query in queries["aparte"]:
            sources = (
                set(query["expected_sources"])
                if query.get("expected_sources")
                else ({query["source_id"]} if query.get("source_id") else set())
            )
            if sources and sources.issubset(held_out):
                query["reserved_originals_group"] = group_name

    return {
        "seed": seed,
        "benchmark_data": str(benchmark_data),
        "groups": groups,
        "composed_apart": composed_apart,
        "queries": queries,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--benchmark-data",
        type=Path,
        default=DEFAULT_BENCHMARK_DATA,
    )
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    split = build_split(args.benchmark_data, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(split, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"reparto escrito en {args.output}")
    print(f"seed={split['seed']}")
    for group_name in ("ajuste", "prueba"):
        members = split["groups"][group_name]
        print(
            f"{group_name}: indexados={len(members['indexed_originals'])} "
            f"reservados={len(members['held_out_originals'])} "
            f"consultas={len(split['queries'][group_name])}"
        )
    print(f"aparte: consultas={len(split['queries']['aparte'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
