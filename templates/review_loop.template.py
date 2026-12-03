#!/usr/bin/env python3
"""Provider-agnostic bounded self-review loop skeleton (stdlib only).

Replace the six adapter functions (generate_items, preflight_check,
prepare_review_artifacts, judge_items, apply_patch, export_final) with
your pipeline's concrete CLI/API calls.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

VERDICT_RE = re.compile(r"^VERDICT:\s+(SHIP|FIX\s+\[([A-Za-z0-9_,\s-]+)\])$")
ITEM_ID_RE = re.compile(r"^(?:[-*]\s*)?`?item_id`?\s*:\s*`?([A-Za-z0-9_-]+)`?$")
TRANSCRIBED_RE = re.compile(r"^(?:[-*]\s*)?`?transcribed_text`?\s*:\s*(.*)$")


def item_spec_hash(item: dict[str, Any]) -> str:
    """Stable hash of an item's spec definition for cross-run SHIP locking."""
    canonical = {
        "output_path": item.get("output_path"),
        "params": item.get("params"),
        "checks": item.get("checks"),
    }
    blob = json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def validate_observability(spec: dict[str, Any]) -> list[str]:
    """Fail fast when reviewer sampling rate or resolution cannot resolve target defects."""
    errors: list[str] = []
    modality = str(spec.get("modality", "")).lower()
    obs = spec.get("observability", {})

    if modality == "video" and isinstance(obs.get("video"), dict):
        v = obs["video"]
        src_fps = float(v.get("source_fps", 0))
        eff_fps = float(v.get("segment_review_fps") or v.get("review_fps") or 0)
        min_defect = float(v.get("min_defect_frames", 0))
        if src_fps > 0 and eff_fps > 0 and min_defect > 0:
            interval = src_fps / eff_fps
            limit = min_defect / 2.0
            if interval > limit:
                errors.append(
                    f"Video observability too coarse: source_fps/effective_fps = {src_fps:g}/{eff_fps:g} = "
                    f"{interval:.2f}f > min_defect_frames/2 ({limit:.2f}f). Increase segment_review_fps."
                )

    if modality == "image" and isinstance(obs.get("image"), dict):
        im = obs["image"]
        res = im.get("target_resolution") or []
        max_edge = float(im.get("judge_max_edge_px", 0))
        detail_px = float(im.get("detail_height_px", 0))
        min_detail = float(im.get("min_detail_px", 20))
        roi_crops = im.get("roi_crops") or []
        if len(res) == 2 and max_edge > 0 and detail_px > 0:
            scale = min(1.0, max_edge / max(float(res[0]), float(res[1])))
            eff_detail = detail_px * scale
            if eff_detail < min_detail and not roi_crops:
                errors.append(
                    f"Image observability too coarse: effective_detail_px = {detail_px:g} * {scale:.3f} = "
                    f"{eff_detail:.1f}px < {min_detail:g}px with no roi_crops configured."
                )

    return errors


def extract_transcribed_texts(review_text: str) -> dict[str, str]:
    """Extract per-item blind verbatim transcriptions from reviewer notes."""
    result: dict[str, str] = {}
    current_id: str | None = None
    for raw_line in review_text.splitlines():
        line = raw_line.strip()
        m_id = ITEM_ID_RE.match(line)
        if m_id:
            current_id = m_id.group(1)
            continue
        m_txt = TRANSCRIBED_RE.match(line)
        if m_txt and current_id:
            val = m_txt.group(1).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"', "`"):
                val = val[1:-1]
            result[current_id] = val
    return result


def enforce_exact_text_gate(
    spec: dict[str, Any],
    reviewed_ids: list[str],
    review_text: str,
) -> dict[str, str]:
    """Deterministically override VLM false-positive SHIP when transcribed_text != exact_text."""
    items_by_id = {item["item_id"]: item for item in spec["items"]}
    transcribed = extract_transcribed_texts(review_text)
    overrides: dict[str, str] = {}
    for iid in reviewed_ids:
        expected = items_by_id[iid].get("checks", {}).get("exact_text")
        if not expected:
            continue
        actual = transcribed.get(iid)
        if actual is None:
            overrides[iid] = f"missing transcribed_text (expected {expected!r})"
        elif " ".join(actual.split()) != " ".join(str(expected).split()):
            overrides[iid] = f"exact_text mismatch: got {actual!r}, expected {expected!r}"
    return overrides


def parse_verdict(review_text: str, valid_ids: set[str]) -> tuple[str, list[str], str | None]:
    """Parse strict final verdict line. Never defaults to SHIP on ambiguity."""
    lines = [line.strip() for line in review_text.splitlines() if line.strip()]
    if not lines:
        return "PARSE_ERROR", [], "Empty reviewer response"

    last_line = lines[-1]
    match = VERDICT_RE.match(last_line)
    if not match:
        return "PARSE_ERROR", [], f"Unparseable verdict line: {last_line!r}"

    if match.group(1) == "SHIP":
        return "SHIP", [], None

    raw_ids = [item.strip() for item in match.group(2).split(",") if item.strip()]
    if not raw_ids:
        return "PARSE_ERROR", [], f"FIX verdict had empty id list: {last_line!r}"

    unknown = [item for item in raw_ids if item not in valid_ids]
    if unknown:
        return "PARSE_ERROR", [], f"FIX verdict referenced unknown item_ids: {unknown}"

    # Deduplicate while preserving order
    deduped = list(dict.fromkeys(raw_ids))
    return "FIX", deduped, None


# --- Pipeline adapters (override for your concrete video / image workflow) ---

def generate_items(spec: dict[str, Any], target_ids: list[str], round_num: int, out_dir: Path) -> None:
    """Generate or re-render ONLY target_ids using values from spec."""
    raise NotImplementedError("Wire your video/image generator for target_ids")


def preflight_check(spec: dict[str, Any], target_ids: list[str], out_dir: Path) -> dict[str, list[str]]:
    """0-token deterministic checks. Return {item_id: [error_messages]} for failing items."""
    failures: dict[str, list[str]] = {}
    items_by_id = {item["item_id"]: item for item in spec["items"]}
    for item_id in target_ids:
        item = items_by_id[item_id]
        path = Path(item["output_path"])
        if not path.is_absolute():
            path = out_dir / path
        if not path.exists() or path.stat().st_size == 0:
            failures.setdefault(item_id, []).append(f"Missing or empty output: {path}")
    return failures


def prepare_review_artifacts(spec: dict[str, Any], target_ids: list[str], round_num: int, out_dir: Path) -> dict[str, Any]:
    """Build contact sheets, high-fps slices, ROI crops, or reference strips."""
    return {"round": round_num, "target_ids": target_ids}


def judge_items(
    spec: dict[str, Any],
    target_ids: list[str],
    artifacts: dict[str, Any],
    review_prompt: str,
    round_num: int,
    reasoning_level: str,
) -> str:
    """Call multimodal reviewer and return raw review text ending with VERDICT: ...

    Prompt-cache contract: place the static `review_prompt` first (system or prefix
    block) and append dynamic per-round spec slices, preflight notes, and media
    artifacts after it so rounds 2-3 hit provider prefix caches.
    """
    raise NotImplementedError("Wire your VLM/API reviewer returning strict VERDICT line")


def apply_patch(
    spec: dict[str, Any],
    failed_ids: list[str],
    review_notes: str,
    preflight_failures: dict[str, list[str]],
    round_num: int,
    reasoning_level: str,
) -> tuple[dict[str, Any], list[str]]:
    """Patch ONLY failed_ids in spec (data-layer first). Return (updated_spec, change_log)."""
    raise NotImplementedError("Wire spec-level patcher that updates failed_ids and returns change log")


def export_final(spec: dict[str, Any], out_dir: Path) -> None:
    """Downstream export/publish step. Executed ONLY after verified SHIP."""
    pass


# --- Core bounded loop engine ---

def run_loop(
    spec_path: Path,
    prompt_path: Path,
    out_dir: Path,
    max_rounds: int = 3,
    no_progress_limit: int = 2,
    force_unlock: bool = False,
) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    snapshots_dir = out_dir / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    review_log_path = out_dir / "review.md"
    locks_path = out_dir / "ship_locks.json"

    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    review_prompt = prompt_path.read_text(encoding="utf-8")
    all_ids = [item["item_id"] for item in spec["items"]]
    items_by_id = {item["item_id"]: item for item in spec["items"]}

    log_lines = [
        f"# Self-Review Log: {spec.get('pipeline_name', spec_path.stem)}",
        f"- Max rounds: {max_rounds}",
        f"- Total items: {len(all_ids)} ({', '.join(all_ids)})",
        "",
    ]

    # 0. Startup observability guard (fail fast before spending generation/VLM tokens)
    obs_errors = validate_observability(spec)
    if obs_errors:
        log_lines.extend([
            "## Startup — HALT: OBSERVABILITY_ERROR",
            *[f"- {err}" for err in obs_errors],
            "- Downstream export skipped. Fix observability config in spec first.",
            "",
        ])
        review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
        return 5

    # Restore cross-run SHIP locks for unchanged items with existing non-empty outputs
    ship_locks: dict[str, str] = {}
    if not force_unlock and locks_path.exists():
        try:
            ship_locks = json.loads(locks_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            ship_locks = {}

    locked_shipped: set[str] = set()
    for iid in all_ids:
        item = items_by_id[iid]
        out_file = Path(item["output_path"])
        if not out_file.is_absolute():
            out_file = out_dir / out_file
        if ship_locks.get(iid) == item_spec_hash(item) and out_file.exists() and out_file.stat().st_size > 0:
            locked_shipped.add(iid)

    active_ids = [iid for iid in all_ids if iid not in locked_shipped]
    if not active_ids:
        log_lines.extend([
            "## Pre-check",
            f"- All items already locked SHIP with unchanged spec hashes: {', '.join(sorted(locked_shipped))}",
            "- Result: **VERDICT: SHIP (cached)**",
            "",
        ])
        review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
        export_final(spec, out_dir)
        return 0

    reasoning = spec.get("reasoning") or {}
    initial_level = reasoning.get("initial_level", "default")
    fix_level = reasoning.get("fix_level", "default")

    last_failed_signature: tuple[str, ...] | None = None
    consecutive_same_failures = 0

    for rnd in range(1, max_rounds + 1):
        level = initial_level if rnd == 1 else fix_level
        # Snapshot immutable spec before this round runs
        shutil.copy2(spec_path, snapshots_dir / f"spec.r{rnd}.json")

        # 1. Generate ONLY non-locked active_ids
        generate_items(spec, active_ids, rnd, out_dir)

        # 2. 0-token deterministic preflight
        preflight_failures = preflight_check(spec, active_ids, out_dir)
        ready_for_judge = [iid for iid in active_ids if iid not in preflight_failures]

        # 3. Multimodal review only on items that passed preflight
        judge_failed: list[str] = []
        text_overrides: dict[str, str] = {}
        notes = ""
        if ready_for_judge:
            artifacts = prepare_review_artifacts(spec, ready_for_judge, rnd, out_dir)
            notes = judge_items(spec, ready_for_judge, artifacts, review_prompt, rnd, level)
            verdict, judge_failed, err = parse_verdict(notes, set(ready_for_judge))
            if verdict == "PARSE_ERROR":
                log_lines.extend([
                    f"## Round {rnd} (reasoning: {level}) — HALT: PARSE_ERROR",
                    f"Error: {err}",
                    "```text",
                    notes.strip(),
                    "```",
                    "Downstream export skipped. Human intervention required.",
                    "",
                ])
                review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
                return 2
            text_overrides = enforce_exact_text_gate(spec, ready_for_judge, notes)
            for iid, reason in text_overrides.items():
                preflight_failures.setdefault(iid, []).append(f"deterministic_override:{reason}")

        failed_ids = list(dict.fromkeys(list(preflight_failures.keys()) + judge_failed))
        newly_shipped = [iid for iid in active_ids if iid not in failed_ids]
        locked_shipped.update(newly_shipped)

        # Persist cross-run SHIP locks for every locked item
        cur_items_by_id = {item["item_id"]: item for item in spec["items"]}
        for iid in newly_shipped:
            ship_locks[iid] = item_spec_hash(cur_items_by_id[iid])
        locks_path.write_text(json.dumps(ship_locks, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        log_lines.append(f"## Round {rnd} (reasoning: {level})")
        log_lines.append(f"- Reviewed: {', '.join(active_ids)}")
        log_lines.append(f"- Locked SHIP: {', '.join(sorted(locked_shipped)) or 'none'}")
        if preflight_failures:
            log_lines.append(f"- Preflight / deterministic overrides: {json.dumps(preflight_failures, ensure_ascii=False)}")
        if notes:
            log_lines.extend(["### Reviewer notes", "```text", notes.strip(), "```"])

        if not failed_ids:
            log_lines.extend(["- Result: **VERDICT: SHIP**", ""])
            review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
            export_final(spec, out_dir)
            return 0

        # Check no-progress halt before burning another round
        sig = tuple(sorted(failed_ids))
        if sig == last_failed_signature:
            consecutive_same_failures += 1
        else:
            last_failed_signature = sig
            consecutive_same_failures = 1

        if rnd < max_rounds and consecutive_same_failures >= no_progress_limit:
            log_lines.extend([
                f"- Result: **HALT (no progress across {no_progress_limit} consecutive rounds)**",
                f"- Still failing: {', '.join(failed_ids)}",
                "- Downstream export skipped. Handing off to human.",
                "",
            ])
            review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
            return 3

        if rnd == max_rounds:
            break

        # 4. Explicit data-layer patch written back to spec_path
        before_items = {item["item_id"]: copy.deepcopy(item) for item in spec["items"]}
        updated_spec, changes = apply_patch(
            copy.deepcopy(spec),
            failed_ids,
            notes,
            preflight_failures,
            rnd,
            fix_level,
        )

        # Enforce immutability of already-SHIPped items after patching
        after_items = {item["item_id"]: item for item in updated_spec.get("items", [])}
        violated = [iid for iid in sorted(locked_shipped) if after_items.get(iid) != before_items[iid]]
        if violated:
            log_lines.extend([
                f"## Round {rnd} — HALT: LOCK_VIOLATION",
                f"- apply_patch mutated locked SHIP item(s): {', '.join(violated)}",
                "- Spec write-back aborted and downstream export skipped.",
                "",
            ])
            review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
            return 4

        updated_spec["spec_version"] = int(spec.get("spec_version", 1)) + 1
        spec_path.write_text(json.dumps(updated_spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        spec = updated_spec
        active_ids = failed_ids

        log_lines.append("### Applied spec patch (written back to spec)")
        for change in changes:
            log_lines.append(f"- {change}")
        log_lines.append("")

    # Hard ceiling reached: never run export_final()
    log_lines.extend([
        f"## Ceiling reached ({max_rounds} rounds)",
        f"- Unresolved item_ids: {', '.join(active_ids)}",
        f"- Locked SHIP item_ids: {', '.join(sorted(locked_shipped)) or 'none'}",
        f"- Spec snapshots saved in: {snapshots_dir}",
        "- Downstream export skipped. Handing off to human.",
        "",
    ])
    review_log_path.write_text("\n".join(log_lines), encoding="utf-8")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Bounded self-review loop runner")
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--prompt", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--force-unlock", action="store_true", help="Ignore persisted SHIP locks")
    args = parser.parse_args()
    return run_loop(
        args.spec,
        args.prompt,
        args.out,
        max_rounds=args.max_rounds,
        force_unlock=args.force_unlock,
    )


if __name__ == "__main__":
    sys.exit(main())
