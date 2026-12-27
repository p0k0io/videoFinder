"""Ejecuta una pasada de /search para un grupo del reparto, con sus negativos extra."""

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


def _git_state() -> tuple[str, bool]:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    )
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
        if filename.endswith("_orig.mp4"):
            filename = filename[: -len("_orig.mp4")]
        mapping[video_id] = filename
    return mapping


def _query_rows(split: dict[str, Any], group: str) -> list[dict[str, Any]]:
    rows = [dict(row) for row in split["queries"][group]]
    extra = []
    for row in split["queries"]["aparte"]:
        if row.get("reserved_originals_group") != group:
            continue
        copied = dict(row)
        copied["negative"] = True
        copied["extra_negative"] = True
        copied["original_benchmark"] = row["benchmark"]
        extra.append(copied)
    return rows + extra


def _matches(
    payload: dict[str, Any], video_map: dict[str, str]
) -> list[dict[str, Any]]:
    rows = []
    for rank, match in enumerate((payload.get("matches") or [])[:10], 1):
        rows.append(
            {
                "rank": rank,
                "video_id": match.get("video_id"),
                "source_id": video_map.get(match.get("video_id")),
                "match_type": match.get("match_type"),
                "confidence": match.get("confidence"),
                "matched_frames": match.get("matched_frames"),
                "matched_pairs": match.get("matched_pairs"),
                "total_matches": match.get("total_matches"),
                "evidence_pairs": match.get("evidence_pairs"),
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
                "sequence_length_seconds": match.get(
                    "sequence_length_seconds"
                ),
                "coverage_new": match.get("coverage_new"),
                "coverage_candidate": match.get("coverage_candidate"),
            }
        )
    return rows


def _stats_summary(
    records: list[dict[str, Any]], group: str
) -> dict[str, Any]:
    positives = [r for r in records if not r["negative"]]
    negatives = [r for r in records if r["negative"]]
    hits = sum(1 for r in positives if r["hit"] is True)
    wrong = [r for r in positives if r["n_matches"] > 0 and r["hit"] is not True]
    no_result = [r for r in positives if r["n_matches"] == 0]
    neg_current = [
        r for r in negatives if not r.get("extra_negative")
    ]
    neg_extra = [r for r in negatives if r.get("extra_negative")]
    details = []
    for r in negatives:
        if r["n_matches"] > 0:
            top = r["matches"][0] if r["matches"] else {}
            details.append(
                {
                    "query_id": r["query_id"],
                    "subset": (
                        "aparte_reservado_" + group
                        if r.get("extra_negative")
                        else "negatives"
                    ),
                    "top1_source": r["top1_source"],
                    "top1_match_type": r["top1_match_type"],
                    "confidence": top.get("confidence"),
                    "n_matches": r["n_matches"],
                }
            )
    categories: dict[str, dict[str, int]] = {}
    for r in positives:
        cat = r.get("original_benchmark") or r["benchmark"]
        info = categories.setdefault(cat, {"n": 0, "hits": 0})
        info["n"] += 1
        if r["hit"] is True:
            info["hits"] += 1

    def percentile(values: list[float], pct: float) -> float:
        return float(np.percentile(np.array(values, dtype=float), pct))

    client_ms = [float(r["client_elapsed_ms"]) for r in records]
    phase_stats = {}
    for phase in PHASES:
        values = [
            float(r["timings_ms"][phase])
            for r in records
            if r.get("timings_ms")
            and r["timings_ms"].get(phase) is not None
        ]
        if values:
            phase_stats[phase] = {
                "n": len(values),
                "median_ms": round(float(np.median(values)), 3),
                "p95_ms": round(percentile(values, 95), 3),
            }
    return {
        "positives": len(positives),
        "hits": hits,
        "wrong_top1": len(wrong),
        "wrong_top1_ids": [r["query_id"] for r in wrong],
        "no_result": len(no_result),
        "no_result_ids": [r["query_id"] for r in no_result],
        "categories": categories,
        "negatives": len(negatives),
        "negatives_negatives_category": len(neg_current),
        "negatives_extra": len(neg_extra),
        "negatives_with_response": len(details),
        "negatives_negatives_category_with_response": sum(
            1 for d in details if d["subset"] == "negatives"
        ),
        "negatives_extra_with_response": sum(
            1 for d in details if d["subset"] != "negatives"
        ),
        "negative_details": details,
        "client_elapsed_ms": {
            "n": len(client_ms),
            "median_ms": round(float(np.median(client_ms)), 3),
            "p95_ms": round(percentile(client_ms, 95), 3),
        },
        "phase_stats": phase_stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--split", type=Path, default=DEFAULT_SPLIT)
    parser.add_argument("--group", choices=["ajuste", "prueba"], required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--new-run", action="store_true")
    args = parser.parse_args()

    split = json.loads(args.split.read_text(encoding="utf-8"))
    benchmark_data = Path(split["benchmark_data"])
    rows = _query_rows(split, args.group)
    args.raw.parent.mkdir(parents=True, exist_ok=True)
    done_ids: set[str] = set()
    records: list[dict[str, Any]] = []
    if args.raw.exists() and not args.new_run:
        for line in args.raw.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                records.append(record)
                done_ids.add(record["query_id"])
    else:
        args.raw.write_text("", encoding="utf-8")

    commit, dirty = _git_state()
    with httpx.Client(timeout=httpx.Timeout(300.0, connect=10.0)) as client:
        video_map = _discover_video_map(client, args.base_url)
        print(
            f"commit={commit} dirty={dirty} videos={len(video_map)} "
            f"consultas={len(rows)} pendientes={sum(1 for r in rows if r['id'] not in done_ids)}",
            flush=True,
        )
        started_all = time.time()
        with open(args.raw, "a", encoding="utf-8") as output:
            for index, row in enumerate(rows, 1):
                if row["id"] in done_ids:
                    continue
                video_path = benchmark_data / row["file"]
                with open(video_path, "rb") as handle:
                    started = time.perf_counter()
                    response = client.post(
                        f"{args.base_url}/search",
                        files={
                            "file": (
                                row["filename"],
                                handle,
                                "application/octet-stream",
                            )
                        },
                    )
                    elapsed_ms = round(
                        (time.perf_counter() - started) * 1000.0, 3
                    )
                payload = response.json() if response.status_code == 200 else None
                matches = (
                    payload.get("matches") or [] if payload else []
                )
                expected = list(row.get("expected_sources") or [])
                negative = bool(row.get("negative"))
                top1_source = (
                    video_map.get(matches[0].get("video_id"))
                    if matches
                    else None
                )
                record = {
                    "query_id": row["id"],
                    "commit": commit,
                    "worktree_dirty": dirty,
                    "group": args.group,
                    "benchmark": row["benchmark"],
                    "original_benchmark": row.get("original_benchmark"),
                    "assignment": row.get("assignment"),
                    "negative": negative,
                    "extra_negative": bool(row.get("extra_negative")),
                    "source_id": row.get("source_id"),
                    "expected_sources": expected,
                    "http_status": response.status_code,
                    "client_elapsed_ms": elapsed_ms,
                    "timings_ms": payload.get("timings_ms") if payload else None,
                    "scoring_version": (
                        payload.get("scoring_version") if payload else None
                    ),
                    "n_matches": len(matches),
                    "top1_source": top1_source,
                    "top1_match_type": (
                        matches[0].get("match_type") if matches else None
                    ),
                    "hit": (
                        (top1_source in expected)
                        if not negative and top1_source is not None
                        else None
                    ),
                    "matches": _matches(payload, video_map) if payload else [],
                    "recorded_at": datetime.now(timezone.utc).isoformat(
                        timespec="seconds"
                    ),
                }
                records.append(record)
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
                output.flush()
                if index % 20 == 0 or index == len(rows):
                    print(
                        f"{index}/{len(rows)} {row['id']} hit={record['hit']} "
                        f"n={record['n_matches']} elapsed={time.time() - started_all:.1f}s",
                        flush=True,
                    )

    summary = _stats_summary(records, args.group)
    report_lines = [
        f"# /search grupo `{args.group}` - 1 pasada",
        "",
        f"- Commit: `{commit}` (worktree_dirty={dirty})",
        f"- Positivas: {summary['positives']}",
        f"- Aciertos Top-1: {summary['hits']}/{summary['positives']}",
        f"- Videos equivocados / Top-1 erróneos: {summary['wrong_top1']}",
        f"- Sin resultado: {summary['no_result']}",
        f"- No indexados con respuesta: {summary['negatives_with_response']}/{summary['negatives']} "
        f"(negatives={summary['negatives_negatives_category_with_response']}/{summary['negatives_negatives_category']}, "
        f"aparte={summary['negatives_extra_with_response']}/{summary['negatives_extra']})",
        "",
        "| Categoría | N | Aciertos |",
        "|---|---:|---:|",
    ]
    for category in sorted(summary["categories"]):
        info = summary["categories"][category]
        report_lines.append(
            f"| {category} | {info['n']} | {info['hits']}/{info['n']} |"
        )
    report_lines += [
        "",
        f"- Latencia cliente mediana={summary['client_elapsed_ms']['median_ms']} ms, "
        f"p95={summary['client_elapsed_ms']['p95_ms']} ms",
        "",
        "| Fase | N | Mediana (ms) | p95 (ms) |",
        "|---|---:|---:|---:|",
    ]
    for phase in PHASES:
        info = summary["phase_stats"].get(phase)
        if info:
            report_lines.append(
                f"| {phase} | {info['n']} | {info['median_ms']} | {info['p95_ms']} |"
            )
    args.report.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"JSONL: {args.raw}")
    print(f"informe: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
