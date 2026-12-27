"""Simula relajaciones de scoring por separado sobre respuestas /compare cacheadas."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core import config  # noqa: E402
from app.models.compare import CandidateResult, CompareResponse  # noqa: E402
from app.models.search import SearchMatch  # noqa: E402
from app.services import scoring  # noqa: E402
from app.services.candidates import CandidateGroup, RawMatch  # noqa: E402
from app.services.temporal import verify_candidates  # noqa: E402

DEFAULT_SPLIT = PROJECT_ROOT / "config" / "benchmark_split.json"
DEFAULT_CACHE = Path(
    r"D:\proyectos\videoFinder_eval\compare_cache_ajuste.jsonl"
)
DEFAULT_EXTRA_CACHE = Path(
    r"D:\proyectos\videoFinder_eval\compare_cache_ajuste_extra_negatives.jsonl"
)
DEFAULT_RAW = PROJECT_ROOT / "config" / "benchmark_v2_ajuste_raw.jsonl"
DEFAULT_REPORT = PROJECT_ROOT / "config" / "benchmark_v2_ajuste_relaxations.md"


@dataclass(frozen=True)
class Variant:
    name: str
    description: str
    min_matches: int = config.TEMPORAL_MIN_MATCHES
    single_hash_min: float | None = None
    include_probable: bool = config.SCORE_INCLUDE_PROBABLE
    partial_min: float = config.SCORE_CONFIDENCE_PARTIAL_MIN


VARIANTS = (
    Variant("baseline", "doble hash, confianza >= 0.50"),
    Variant(
        "confianza_0.40",
        "doble hash, confianza >= 0.40",
        partial_min=0.40,
    ),
    Variant(
        "un_solo_hash",
        "aceptar un solo hash con confianza >= 0.50 (doble hash >= 0.50)",
        single_hash_min=0.50,
        partial_min=0.50,
    ),
    Variant(
        "ambas_juntas",
        "un solo hash o doble hash con confianza >= 0.40",
        single_hash_min=0.40,
        partial_min=0.40,
    ),
    Variant(
        "solo_hash_0.60",
        "un solo hash exige confianza >= 0.60; doble hash >= 0.40",
        single_hash_min=0.60,
        partial_min=0.40,
    ),
    Variant(
        "solo_hash_0.70",
        "un solo hash exige confianza >= 0.70; doble hash >= 0.40",
        single_hash_min=0.70,
        partial_min=0.40,
    ),
)


def discover_videos(
    base_url: str,
) -> tuple[dict[str, str], dict[str, int]]:
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
        stats = client.get(f"{base_url}/stats").json()
        total = int(stats.get("videos_total") or 0)
        video_map: dict[str, str] = {}
        durations: dict[str, int] = {}
        for index in range(1, total + 1):
            video_id = f"vid_{index:06d}"
            response = client.get(f"{base_url}/videos/{video_id}")
            if response.status_code != 200:
                continue
            record = response.json()
            filename = record.get("original_filename") or ""
            if filename.endswith("_orig.mp4"):
                filename = filename[: -len("_orig.mp4")]
            video_map[video_id] = filename
            duration = record.get("duration_seconds")
            if duration is not None:
                durations[video_id] = int(round(float(duration) * 1_000_000))
    return video_map, durations


def _group_from_candidate(candidate: CandidateResult) -> CandidateGroup:
    raw_matches: list[RawMatch] = []
    for match in candidate.matches:
        for algorithm, evidence in match.algorithms.items():
            raw_matches.append(
                RawMatch(
                    query_frame_index=match.query_frame_index,
                    query_timestamp_us=match.query_timestamp_us,
                    candidate_video_id=candidate.candidate_video_id,
                    candidate_hash_id=match.candidate_hash_id,
                    candidate_timestamp_us=match.candidate_timestamp_us,
                    algorithm=algorithm,
                    distance=int(evidence.distance),
                    orientation_index=candidate.orientation_index or 0,
                )
            )
    return CandidateGroup(
        candidate_video_id=candidate.candidate_video_id,
        phash_matches=candidate.phash_matches,
        blockhash_matches=candidate.blockhash_matches,
        total_matches=candidate.total_matches,
        matches=raw_matches,
        orientation_index=candidate.orientation_index or 0,
    )


def _verified_to_candidate(verified: Any) -> CandidateResult:
    return CandidateResult(
        candidate_video_id=verified.candidate_video_id,
        phash_matches=verified.phash_matches,
        blockhash_matches=verified.blockhash_matches,
        total_matches=verified.total_matches,
        matches=[
            {
                "query_frame_index": match.query_frame_index,
                "query_timestamp_us": match.query_timestamp_us,
                "candidate_hash_id": match.candidate_hash_id,
                "candidate_timestamp_us": match.candidate_timestamp_us,
                "algorithms": {
                    name: {"distance": distance}
                    for name, distance in match.algorithms.items()
                },
            }
            for match in verified.matches
        ],
        segments=verified.segments,
        orientation_index=verified.orientation_index,
        evidence_pairs=verified.evidence_pairs,
    )


def _apply_variant_to_compare(
    compare_response: CompareResponse,
    durations: dict[str, int],
    variant: Variant,
) -> CompareResponse:
    if variant.min_matches == config.TEMPORAL_MIN_MATCHES:
        return compare_response
    groups = [
        _group_from_candidate(candidate)
        for candidate in compare_response.candidates
    ]
    verified = verify_candidates(
        groups,
        new_duration_us=compare_response.query.duration_us,
        candidate_durations_us=durations,
        min_matches=variant.min_matches,
    )
    return CompareResponse(
        query=compare_response.query,
        candidates=[_verified_to_candidate(item) for item in verified],
    )


def _score_variant(
    compare_response: CompareResponse,
    durations: dict[str, int],
    variant: Variant,
) -> list[SearchMatch]:
    results: list[SearchMatch] = []
    for candidate in compare_response.candidates:
        match = scoring.score_candidate(
            candidate,
            query_frame_count=compare_response.query.frame_count,
            new_duration_us=compare_response.query.duration_us,
            candidate_durations_us=durations,
        )
        if candidate.segments:
            scored = [
                (
                    segment,
                    scoring.score_segment_metrics(
                        segment, compare_response.query.frame_count
                    ),
                )
                for segment in candidate.segments
            ]
            best_segment, metrics = max(
                scored,
                key=lambda item: (
                    item[1]["matched_frames"],
                    item[1]["confidence"],
                    item[1]["coverage_new"],
                    item[1]["coverage_candidate"],
                ),
            )
            confidence = metrics["confidence"]
            has_agreement = {"phash", "blockhash"}.issubset(
                best_segment.algorithms
            )
            if has_agreement:
                if (
                    best_segment.relation == "full"
                    and confidence
                    >= config.SCORE_CONFIDENCE_VISUAL_DUPLICATE_MIN
                ):
                    match_type = "visual_duplicate"
                elif confidence >= variant.partial_min:
                    match_type = "partial_match"
                elif variant.include_probable:
                    match_type = "probable_match"
                else:
                    match_type = "no_match"
            elif (
                variant.single_hash_min is not None
                and confidence >= variant.single_hash_min
            ):
                if (
                    best_segment.relation == "full"
                    and confidence
                    >= config.SCORE_CONFIDENCE_VISUAL_DUPLICATE_MIN
                ):
                    match_type = "visual_duplicate"
                elif confidence >= variant.single_hash_min:
                    match_type = "partial_match"
                elif variant.include_probable:
                    match_type = "probable_match"
                else:
                    match_type = "no_match"
            elif variant.include_probable:
                match_type = "probable_match"
            else:
                match_type = "no_match"
        else:
            match_type = (
                "probable_match" if variant.include_probable else "no_match"
            )
        match.match_type = match_type
        if match.match_type == "no_match" and config.SCORE_EXCLUDE_NO_MATCH:
            continue
        results.append(match)
    results.sort(
        key=lambda item: (
            0 if item.match_type == "exact_duplicate" else 1,
            -(item.matched_frames or 0),
            scoring._normalized_distance(item),
            -item.confidence,
            item.video_id,
        )
    )
    return results


def _evaluate(
    records: list[dict[str, Any]],
    video_map: dict[str, str],
    durations: dict[str, int],
    variant: Variant,
) -> dict[str, Any]:
    positives = [r for r in records if not r["negative"]]
    negatives = [r for r in records if r["negative"]]
    hit_by_query: dict[str, bool] = {}
    wrong_top1: list[str] = []
    no_result: list[str] = []
    for record in positives:
        response = CompareResponse.model_validate(record["response"])
        response = _apply_variant_to_compare(response, durations, variant)
        matches = _score_variant(response, durations, variant)
        expected = set(record["expected_sources"])
        if not matches:
            hit_by_query[record["query_id"]] = False
            no_result.append(record["query_id"])
            continue
        top1_source = video_map.get(matches[0].video_id)
        hit = top1_source in expected
        hit_by_query[record["query_id"]] = hit
        if not hit:
            wrong_top1.append(record["query_id"])
    wrong_negatives: list[dict[str, Any]] = []
    for record in negatives:
        response = CompareResponse.model_validate(record["response"])
        response = _apply_variant_to_compare(response, durations, variant)
        matches = _score_variant(response, durations, variant)
        if matches:
            top = matches[0]
            wrong_negatives.append(
                {
                    "query_id": record["query_id"],
                    "benchmark": record.get("benchmark"),
                    "subset": (
                        "aparte_reservado_ajuste"
                        if record.get("extra_negative")
                        else "negatives"
                    ),
                    "top1_source": video_map.get(top.video_id),
                    "match_type": top.match_type,
                    "confidence": top.confidence,
                    "orientation_index": top.orientation_index,
                    "n_matches": len(matches),
                }
            )
    negatives_current = [
        item
        for item in wrong_negatives
        if item["subset"] == "negatives"
    ]
    negatives_extra = [
        item
        for item in wrong_negatives
        if item["subset"] != "negatives"
    ]
    return {
        "positives": len(positives),
        "hits": sum(1 for value in hit_by_query.values() if value),
        "misses": len(positives)
        - sum(1 for value in hit_by_query.values() if value),
        "wrong_top1": len(wrong_top1),
        "no_result": len(no_result),
        "hit_by_query": hit_by_query,
        "wrong_top1_ids": wrong_top1,
        "no_result_ids": no_result,
        "negatives": len(negatives),
        "negatives_current": sum(
            1 for r in negatives if not r.get("extra_negative")
        ),
        "negatives_extra": sum(
            1 for r in negatives if r.get("extra_negative")
        ),
        "negatives_with_response": len(wrong_negatives),
        "negatives_current_with_response": len(negatives_current),
        "negatives_extra_with_response": len(negatives_extra),
        "wrong_negative_details": wrong_negatives,
    }


def _extra_negative_ids(split: dict[str, Any]) -> set[str]:
    reserved_ajuste = set(split["groups"]["ajuste"]["held_out_originals"])
    ids: set[str] = set()
    for query in split["queries"]["aparte"]:
        sources = (
            set(query["expected_sources"])
            if query.get("expected_sources")
            else ({query["source_id"]} if query.get("source_id") else set())
        )
        if sources and sources.issubset(reserved_ajuste):
            ids.add(query["id"])
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--split", type=Path, default=DEFAULT_SPLIT)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument(
        "--extra-cache", type=Path, default=DEFAULT_EXTRA_CACHE
    )
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    split = json.loads(args.split.read_text(encoding="utf-8"))
    records: list[dict[str, Any]] = []
    for cache_path in (args.cache, args.extra_cache):
        if not cache_path.exists():
            continue
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    extra_ids = _extra_negative_ids(split)
    for record in records:
        if record["query_id"] in extra_ids:
            record["negative"] = True
            record["extra_negative"] = True

    baseline_raw = {
        row["query_id"]: row
        for row in (
            json.loads(line)
            for line in args.raw.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    video_map, durations = discover_videos(args.base_url)

    baseline = _evaluate(records, video_map, durations, VARIANTS[0])
    mismatches = 0
    baseline_neg_ids = {
        item["query_id"]
        for item in baseline["wrong_negative_details"]
        if item["subset"] == "negatives"
    }
    for record in records:
        row = baseline_raw.get(record["query_id"])
        if row is None:
            continue
        expected_hit = (
            bool(row["search"]["hit"]) if not row["negative"] else False
        )
        if baseline["hit_by_query"].get(record["query_id"], False) != expected_hit:
            mismatches += 1
        if row["negative"]:
            expected_neg = row["search"]["n_matches"] > 0
            if (record["query_id"] in baseline_neg_ids) != expected_neg:
                mismatches += 1
    print(f"validación baseline vs JSONL: mismatches={mismatches}")

    evaluations: list[tuple[Variant, dict[str, Any]]] = []
    baseline_hit = baseline["hit_by_query"]
    for variant in VARIANTS:
        result = _evaluate(records, video_map, durations, variant)
        result["recovered"] = sum(
            1
            for qid, hit in result["hit_by_query"].items()
            if hit and not baseline_hit.get(qid, False)
        )
        result["lost"] = sum(
            1
            for qid, hit in result["hit_by_query"].items()
            if not hit and baseline_hit.get(qid, False)
        )
        result["recovered_ids"] = sorted(
            qid
            for qid, hit in result["hit_by_query"].items()
            if hit and not baseline_hit.get(qid, False)
        )
        evaluations.append((variant, result))

    lines = [
        "# Simulación de relajaciones de scoring - grupo ajuste",
        "",
        f"- Generado: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- Positivas: {baseline['positives']}; no indexadas: {baseline['negatives']} "
        f"({baseline['negatives_current']} de categoría negatives + "
        f"{baseline['negatives_extra']} de aparte con todos los originales reservados de ajuste)",
        "- Cada fila aplica una sola variante; el resto de reglas queda como en baseline.",
        "- Simulación offline sobre respuestas /compare cacheadas; no se modificó la configuración del servidor.",
        f"- Validación baseline contra JSONL de /search: mismatches={mismatches}",
        "",
        "| Variante | Relajación | Aciertos Top-1 positivos | Recuperados | Perdidos | Videos equivocados (Top-1 erróneo pos.) | Sin resultado pos. | Respuestas en no indexados | negatives | aparte reservado |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for variant, result in evaluations:
        lines.append(
            f"| {variant.name} | {variant.description} | "
            f"{result['hits']}/{result['positives']} ({result['hits'] / result['positives'] * 100:.1f} %) | "
            f"{result['recovered']} | {result['lost']} | "
            f"{result['wrong_top1']} | {result['no_result']} | "
            f"{result['negatives_with_response']}/{result['negatives']} | "
            f"{result['negatives_current_with_response']}/{result['negatives_current']} | "
            f"{result['negatives_extra_with_response']}/{result['negatives_extra']} |"
        )
    lines.append("")
    lines.append("## Detalle de recuperados y respuestas erróneas")
    lines.append("")
    for variant, result in evaluations:
        lines.append(f"### {variant.name}")
        lines.append("")
        lines.append(
            f"- Recuperados ({result['recovered']}): "
            + (
                ", ".join(result["recovered_ids"])
                if result["recovered_ids"]
                else "ninguno"
            )
        )
        lines.append(
            f"- Videos equivocados / Top-1 erróneos en positivos ({result['wrong_top1']}): "
            + (
                ", ".join(result["wrong_top1_ids"])
                if result["wrong_top1_ids"]
                else "ninguno"
            )
        )
        lines.append(
            f"- Sin resultado en positivos ({result['no_result']}): "
            + (
                ", ".join(result["no_result_ids"])
                if result["no_result_ids"]
                else "ninguno"
            )
        )
        if result["wrong_negative_details"]:
            lines.append(
                "- Respuestas en originales no indexados: "
                + "; ".join(
                    f"[{item['subset']}] {item['query_id']} -> "
                    f"{item['top1_source']} ({item['match_type']}, "
                    f"conf={item['confidence']})"
                    for item in result["wrong_negative_details"]
                )
            )
        else:
            lines.append("- Respuestas en originales no indexados: ninguna")
        lines.append("")
    args.report.write_text("\n".join(lines), encoding="utf-8")
    print(
        "\n".join(lines[: (13 + len(evaluations))])
    )
    print(f"informe: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
