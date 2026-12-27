"""Benchmark de una pasada para un grupo del reparto, contra /compare y /search."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPLIT = PROJECT_ROOT / "config" / "benchmark_split.json"
DEFAULT_RAW = PROJECT_ROOT / "config" / "benchmark_v2_ajuste_raw.jsonl"
DEFAULT_REPORT = PROJECT_ROOT / "config" / "benchmark_v2_ajuste_report.md"
PHASES = (
    "upload",
    "ffprobe",
    "ffmpeg",
    "fingerprints",
    "faiss",
    "metadata",
    "temporal",
    "scoring",
)


def _git(args: list[str]) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip()


def _git_state() -> tuple[str, bool]:
    commit = _git(["rev-parse", "HEAD"])
    dirty = bool(_git(["status", "--porcelain"]))
    return commit, dirty


def _discover_video_map(
    client: httpx.Client, base_url: str
) -> dict[str, str]:
    stats = client.get(f"{base_url}/stats").json()
    total = int(stats.get("videos_total") or 0)
    mapping: dict[str, str] = {}
    for index in range(1, total + 1):
        video_id = f"vid_{index:06d}"
        response = client.get(f"{base_url}/videos/{video_id}")
        if response.status_code != 200:
            continue
        filename = response.json().get("original_filename") or ""
        source_id = filename
        if source_id.endswith("_orig.mp4"):
            source_id = source_id[: -len("_orig.mp4")]
        mapping[video_id] = source_id
    return mapping


def _compare_top10(
    payload: dict[str, Any], video_map: dict[str, str]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rank, candidate in enumerate((payload.get("candidates") or [])[:10], 1):
        segments = candidate.get("segments") or []
        segment_rows = []
        phash_values: list[float] = []
        blockhash_values: list[float] = []
        matched_pairs_total = 0
        average_values: list[float] = []
        for segment in segments:
            distances = segment.get("distances") or {}
            phash_avg = distances.get("phash_avg")
            blockhash_avg = distances.get("blockhash_avg")
            if phash_avg is not None:
                phash_values.append(float(phash_avg))
            if blockhash_avg is not None:
                blockhash_values.append(float(blockhash_avg))
            if segment.get("average_hamming_distance") is not None:
                average_values.append(
                    float(segment["average_hamming_distance"])
                )
            matched_pairs_total += int(segment.get("matched_pairs") or 0)
            segment_rows.append(
                {
                    "matched_pairs": segment.get("matched_pairs"),
                    "relation": segment.get("relation"),
                    "segment_duration_us": segment.get("segment_duration_us"),
                    "distances": distances,
                    "average_hamming_distance": segment.get(
                        "average_hamming_distance"
                    ),
                }
            )
        rows.append(
            {
                "rank": rank,
                "video_id": candidate.get("candidate_video_id"),
                "source_id": video_map.get(
                    candidate.get("candidate_video_id")
                ),
                "total_matches": candidate.get("total_matches"),
                "evidence_pairs": candidate.get("evidence_pairs"),
                "phash_matches": candidate.get("phash_matches"),
                "blockhash_matches": candidate.get("blockhash_matches"),
                "matched_pairs": matched_pairs_total,
                "matched_pairs_max": max(
                    (
                        int(segment.get("matched_pairs") or 0)
                        for segment in segments
                    ),
                    default=0,
                ),
                "n_segments": len(segments),
                "orientation_index": candidate.get("orientation_index"),
                "match_type": None,
                "phash_average_distance": (
                    round(sum(phash_values) / len(phash_values), 2)
                    if phash_values
                    else None
                ),
                "blockhash_average_distance": (
                    round(sum(blockhash_values) / len(blockhash_values), 2)
                    if blockhash_values
                    else None
                ),
                "average_hamming_distance": (
                    round(min(average_values), 2) if average_values else None
                ),
                "segments": segment_rows,
            }
        )
    return rows


def _search_top10(
    payload: dict[str, Any], video_map: dict[str, str]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rank, match in enumerate((payload.get("matches") or [])[:10], 1):
        rows.append(
            {
                "rank": rank,
                "video_id": match.get("video_id"),
                "source_id": video_map.get(match.get("video_id")),
                "total_matches": match.get("total_matches"),
                "evidence_pairs": match.get("evidence_pairs"),
                "matched_pairs": match.get("matched_pairs"),
                "matched_frames": match.get("matched_frames"),
                "match_type": match.get("match_type"),
                "confidence": match.get("confidence"),
                "orientation_index": match.get("orientation_index"),
                "average_hamming_distance": match.get(
                    "average_hamming_distance"
                ),
                "phash_average_distance": match.get(
                    "phash_average_distance"
                ),
                "blockhash_average_distance": match.get(
                    "blockhash_average_distance"
                ),
                "query_interval": match.get("query_interval"),
                "matched_interval": match.get("matched_interval"),
                "sequence_length_seconds": match.get(
                    "sequence_length_seconds"
                ),
                "continuity": match.get("continuity"),
                "coverage_new": match.get("coverage_new"),
                "coverage_candidate": match.get("coverage_candidate"),
                "match_ratio": match.get("match_ratio"),
            }
        )
    return rows


def _expected_rank(
    candidates: list[dict[str, Any]],
    expected_sources: list[str],
    video_map: dict[str, str],
) -> int | None:
    expected = set(expected_sources)
    for rank, candidate in enumerate(candidates, 1):
        source = video_map.get(candidate.get("candidate_video_id"))
        if source in expected:
            return rank
    return None


def _expected_search_rank(
    matches: list[dict[str, Any]],
    expected_sources: list[str],
    video_map: dict[str, str],
) -> int | None:
    expected = set(expected_sources)
    for rank, match in enumerate(matches, 1):
        source = video_map.get(match.get("video_id"))
        if source in expected:
            return rank
    return None


def run_query(
    client: httpx.Client,
    base_url: str,
    benchmark_data: Path,
    row: dict[str, Any],
    group: str,
    video_map: dict[str, str],
    commit: str,
    dirty: bool,
) -> dict[str, Any]:
    video_path = benchmark_data / row["file"]
    expected_sources = list(row.get("expected_sources") or [])
    negative = bool(row.get("negative"))

    with open(video_path, "rb") as handle:
        started = time.perf_counter()
        compare_response = client.post(
            f"{base_url}/compare",
            files={
                "file": (
                    row["filename"],
                    handle,
                    "application/octet-stream",
                )
            },
        )
        compare_elapsed_ms = round(
            (time.perf_counter() - started) * 1000.0, 3
        )
    compare_payload = (
        compare_response.json()
        if compare_response.status_code == 200
        else None
    )

    with open(video_path, "rb") as handle:
        started = time.perf_counter()
        search_response = client.post(
            f"{base_url}/search",
            files={
                "file": (
                    row["filename"],
                    handle,
                    "application/octet-stream",
                )
            },
        )
        search_elapsed_ms = round(
            (time.perf_counter() - started) * 1000.0, 3
        )
    search_payload = (
        search_response.json()
        if search_response.status_code == 200
        else None
    )

    query_frames = (
        compare_payload.get("query", {}).get("frame_count")
        if compare_payload
        else None
    )
    compare_candidates = (
        compare_payload.get("candidates") or [] if compare_payload else []
    )
    search_matches = (
        search_payload.get("matches") or [] if search_payload else []
    )

    compare_correct_rank = (
        _expected_rank(compare_candidates, expected_sources, video_map)
        if not negative
        else None
    )
    search_correct_rank = (
        _expected_search_rank(search_matches, expected_sources, video_map)
        if not negative
        else None
    )
    compare_top1 = (
        video_map.get(compare_candidates[0].get("candidate_video_id"))
        if compare_candidates
        else None
    )
    search_top1 = (
        video_map.get(search_matches[0].get("video_id"))
        if search_matches
        else None
    )

    return {
        "query_id": row["id"],
        "commit": commit,
        "worktree_dirty": dirty,
        "group": group,
        "benchmark": row["benchmark"],
        "assignment": row.get("assignment"),
        "negative": negative,
        "source_id": row.get("source_id"),
        "expected_sources": expected_sources,
        "transformations": row.get("transformations") or [],
        "bucket": row.get("bucket"),
        "recipe": row.get("recipe"),
        "frames_queried": query_frames,
        "compare": {
            "http_status": compare_response.status_code,
            "client_elapsed_ms": compare_elapsed_ms,
            "timings_ms": (
                compare_payload.get("timings_ms")
                if compare_payload
                else None
            ),
            "n_candidates": len(compare_candidates),
            "top10": (
                _compare_top10(compare_payload, video_map)
                if compare_payload
                else []
            ),
            "top1_source": compare_top1,
            "correct_rank": compare_correct_rank,
            "hit": (
                (compare_top1 in expected_sources)
                if not negative and compare_top1 is not None
                else None
            ),
        },
        "search": {
            "http_status": search_response.status_code,
            "client_elapsed_ms": search_elapsed_ms,
            "timings_ms": (
                search_payload.get("timings_ms") if search_payload else None
            ),
            "scoring_version": (
                search_payload.get("scoring_version")
                if search_payload
                else None
            ),
            "n_matches": len(search_matches),
            "top10": (
                _search_top10(search_payload, video_map)
                if search_payload
                else []
            ),
            "top1_source": search_top1,
            "top1_match_type": (
                search_matches[0].get("match_type")
                if search_matches
                else None
            ),
            "correct_rank": search_correct_rank,
            "hit": (
                (search_top1 in expected_sources)
                if not negative and search_top1 is not None
                else None
            ),
        },
        "recorded_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        ),
    }


def _percentile(values: list[float], percentile: float) -> float:
    return float(np.percentile(np.array(values, dtype=float), percentile))


def _phase_stats(records: list[dict[str, Any]], endpoint: str) -> dict:
    phases: dict[str, dict[str, float | int]] = {}
    for phase in PHASES:
        values = [
            float(record[endpoint]["timings_ms"][phase])
            for record in records
            if record[endpoint].get("timings_ms")
            and record[endpoint]["timings_ms"].get(phase) is not None
        ]
        if not values:
            continue
        phases[phase] = {
            "n": len(values),
            "median_ms": round(float(np.median(values)), 3),
            "p95_ms": round(_percentile(values, 95), 3),
        }
    client_values = [
        float(record[endpoint]["client_elapsed_ms"]) for record in records
    ]
    return {
        "phases": phases,
        "client_elapsed_ms": {
            "n": len(client_values),
            "median_ms": round(float(np.median(client_values)), 3),
            "p95_ms": round(_percentile(client_values, 95), 3),
        },
    }


def _format_position_table(
    records: list[dict[str, Any]], endpoint: str
) -> list[str]:
    positives = [r for r in records if not r["negative"]]
    total = len(positives)
    hits = sum(1 for r in positives if r[endpoint]["hit"] is True)
    failures = [r for r in positives if r[endpoint]["hit"] is not True]
    buckets: dict[str, int] = {
        "rank_2": 0,
        "rank_3": 0,
        "rank_4_5": 0,
        "rank_6_10": 0,
        "rank_gt_10": 0,
        "absent": 0,
        "sin_resultado": 0,
    }
    for record in failures:
        result = record[endpoint]
        rank = result.get("correct_rank")
        n = (
            result.get("n_candidates")
            if endpoint == "compare"
            else result.get("n_matches")
        )
        if not n:
            buckets["sin_resultado"] += 1
        elif rank is None:
            buckets["absent"] += 1
        elif rank == 2:
            buckets["rank_2"] += 1
        elif rank == 3:
            buckets["rank_3"] += 1
        elif rank <= 5:
            buckets["rank_4_5"] += 1
        elif rank <= 10:
            buckets["rank_6_10"] += 1
        else:
            buckets["rank_gt_10"] += 1
    lines = [
        f"- **{endpoint}**: {hits}/{total} Top-1 ({hits / total * 100:.2f} %), fallos={len(failures)}"
        if total
        else f"- **{endpoint}**: sin consultas positivas",
    ]
    if failures:
        lines.append(
            "  - posición del correcto en fallos: "
            + ", ".join(f"{key}={value}" for key, value in buckets.items())
        )
    return lines


def build_report(
    records: list[dict[str, Any]], split: dict[str, Any], group: str
) -> str:
    commit, dirty = _git_state()
    positives = [r for r in records if not r["negative"]]
    negatives = [r for r in records if r["negative"]]
    categories = sorted({r["benchmark"] for r in records})
    lines: list[str] = []
    lines.append(f"# Benchmark heuristic_v2 - grupo `{group}` - 1 pasada")
    lines.append("")
    lines.append(f"- Generado: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    lines.append(f"- Commit: `{commit}` (árbol sucio={dirty})")
    lines.append(f"- Semilla del reparto: {split.get('seed')}")
    lines.append(
        f"- Originales del grupo: indexados={len(split['groups'][group]['indexed_originals'])}, "
        f"reservados={len(split['groups'][group]['held_out_originals'])}"
    )
    lines.append(
        f"- Consultas ejecutadas: {len(records)} (positivas={len(positives)}, "
        f"negativas/no indexadas={len(negatives)})"
    )
    lines.append(
        "- Top-1 y posición usan el orden devuelto por cada endpoint (top 10 guardado; "
        "la posición del correcto se calcula sobre la respuesta completa)."
    )
    lines.append("")
    lines.append("## Top-1 por categoría")
    lines.append("")
    lines.append("| Categoría | N | compare Top-1 | search Top-1 |")
    lines.append("|---|---:|---:|---:|")
    for category in categories:
        rows = [r for r in positives if r["benchmark"] == category]
        if not rows:
            continue
        compare_hits = sum(1 for r in rows if r["compare"]["hit"] is True)
        search_hits = sum(1 for r in rows if r["search"]["hit"] is True)
        lines.append(
            f"| {category} | {len(rows)} | {compare_hits}/{len(rows)} "
            f"({compare_hits / len(rows) * 100:.1f} %) | "
            f"{search_hits}/{len(rows)} ({search_hits / len(rows) * 100:.1f} %) |"
        )
    compare_hits_all = sum(
        1 for r in positives if r["compare"]["hit"] is True
    )
    search_hits_all = sum(
        1 for r in positives if r["search"]["hit"] is True
    )
    if positives:
        lines.append(
            f"| **Total positivo** | {len(positives)} | "
            f"{compare_hits_all}/{len(positives)} "
            f"({compare_hits_all / len(positives) * 100:.1f} %) | "
            f"{search_hits_all}/{len(positives)} "
            f"({search_hits_all / len(positives) * 100:.1f} %) |"
        )
    lines.append("")
    lines.append("## Posición del vídeo correcto en los fallos")
    lines.append("")
    lines.extend(_format_position_table(records, "compare"))
    lines.extend(_format_position_table(records, "search"))
    lines.append("")
    lines.append("## Consultas de originales no indexados (negatives del grupo)")
    lines.append("")
    if not negatives:
        lines.append("- Sin consultas en este grupo.")
    else:
        for endpoint in ("compare", "search"):
            wrong = []
            for record in negatives:
                result = record[endpoint]
                if endpoint == "compare":
                    returned = result.get("n_candidates", 0) > 0
                else:
                    returned = result.get("n_matches", 0) > 0
                if returned:
                    wrong.append(record)
            if endpoint == "search":
                lines.append(
                    f"- search: {len(wrong)}/{len(negatives)} consultas devolvieron "
                    "alguna respuesta errónea"
                )
            else:
                lines.append(
                    f"- compare: {len(wrong)}/{len(negatives)} consultas devolvieron "
                    "algún candidato"
                )
            if wrong:
                details = []
                for record in wrong:
                    result = record[endpoint]
                    if endpoint == "search":
                        top = result["top10"][0] if result["top10"] else {}
                        details.append(
                            f"{record['query_id']} -> {top.get('source_id')} "
                            f"({top.get('match_type')})"
                        )
                    else:
                        top = result["top10"][0] if result["top10"] else {}
                        details.append(
                            f"{record['query_id']} -> {top.get('source_id')} "
                            f"(total_matches={top.get('total_matches')})"
                        )
                lines.append("  - " + "; ".join(details))
    lines.append("")
    lines.append("## Tiempos por fase (ms)")
    lines.append("")
    for endpoint in ("compare", "search"):
        stats = _phase_stats(records, endpoint)
        lines.append(f"### /{endpoint}")
        lines.append("")
        lines.append("| Fase | N | Mediana | p95 |")
        lines.append("|---|---:|---:|---:|")
        for phase in PHASES:
            if phase in stats["phases"]:
                info = stats["phases"][phase]
                lines.append(
                    f"| {phase} | {info['n']} | {info['median_ms']:.2f} | {info['p95_ms']:.2f} |"
                )
        client = stats["client_elapsed_ms"]
        lines.append(
            f"| cliente (extremo a extremo) | {client['n']} | "
            f"{client['median_ms']:.2f} | {client['p95_ms']:.2f} |"
        )
        lines.append("")
    lines.append(
        "Notas: los tiempos de fase son los registrados por el servidor por petición; "
        "`scoring` solo aplica a /search y `upload` incluye recibir y hashear el archivo. "
        "p95 = percentil 95 lineal (numpy)."
    )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--split", type=Path, default=DEFAULT_SPLIT)
    parser.add_argument("--group", default="ajuste", choices=["ajuste"])
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--new-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    split = json.loads(args.split.read_text(encoding="utf-8"))
    benchmark_data = Path(split["benchmark_data"])
    rows = list(split["queries"][args.group])
    if args.limit:
        rows = rows[: args.limit]

    args.raw.parent.mkdir(parents=True, exist_ok=True)
    done_ids: set[str] = set()
    records: list[dict[str, Any]] = []
    if args.raw.exists() and not args.new_run:
        for line in args.raw.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                records.append(record)
                done_ids.add(record["query_id"])
    elif args.new_run:
        args.raw.write_text("", encoding="utf-8")

    commit, dirty = _git_state()
    with httpx.Client(timeout=httpx.Timeout(300.0, connect=10.0)) as client:
        video_map = _discover_video_map(client, args.base_url)
        print(f"video map: {len(video_map)} videos", flush=True)
        print(
            f"consultas pendientes: {sum(1 for row in rows if row['id'] not in done_ids)}/{len(rows)}",
            flush=True,
        )
        started_all = time.time()
        with open(args.raw, "a", encoding="utf-8") as output:
            for index, row in enumerate(rows, 1):
                if row["id"] in done_ids:
                    continue
                record = run_query(
                    client,
                    args.base_url,
                    benchmark_data,
                    row,
                    args.group,
                    video_map,
                    commit,
                    dirty,
                )
                records.append(record)
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
                output.flush()
                if index % 10 == 0 or index == len(rows):
                    print(
                        f"{index}/{len(rows)} {row['id']} "
                        f"compare_rank={record['compare']['correct_rank']} "
                        f"search_rank={record['search']['correct_rank']} "
                        f"elapsed={time.time() - started_all:.1f}s",
                        flush=True,
                    )

    report = build_report(records, split, args.group)
    args.report.write_text(report, encoding="utf-8")
    print(f"JSONL: {args.raw}")
    print(f"informe: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
