---
name: self-review-loop
description: Design and scaffold a bounded self-review loop (spec file, structured review prompt, and capped runner script) for AI-generated media pipelines where one model generates and another inspects outputs. Use whenever the user builds or automates quality checks for procedural animation, rendered or AI-generated video, AI image generation batches, or visual layouts, even if they only ask to "auto-check and fix renders" or "re-generate bad images until they pass". Skip for single-pass code review (use code-review), long-running CI/backlog engineering loops (use loop-engineering), one-shot generation with no review loop, or purely deterministic file/link checks that need only a script.
---

# Self-Review Loop

Scaffold a tight, bounded generate-inspect-patch loop for AI media pipelines (video, animation, AI image generation, visual layouts). Every concrete loop you deliver produces three coordinated files: a machine-readable **spec**, a rubric **review prompt**, and a capped **runner script** with real write-back and an export gate.

## Branch pointers

Load only the profile that matches the user's pipeline before writing the three files:

- Video, Remotion/Manim animation, or generative video (`t2v` / `i2v`) -> read [`references/video-profile.md`](references/video-profile.md)
- AI image generation batches, character/product visuals, or layout cards -> read [`references/image-gen-profile.md`](references/image-gen-profile.md)
- Starting skeletons for all three deliverables -> read [`templates/spec.template.json`](templates/spec.template.json), [`templates/review_prompt.template.md`](templates/review_prompt.template.md), and [`templates/review_loop.template.py`](templates/review_loop.template.py)

## Step 0: Gate whether an LLM review loop is warranted

Check if every failure mode can be verified deterministically (file existence, broken links, exact byte/pixel dimensions, valid JSON, zero-alpha bounds). When deterministic checks alone prove correctness, deliver a plain verification script instead of wrapping an LLM judge around it. Use a multimodal review loop only when at least one acceptance check requires perceptual judgment (motion smoothness, easing, framing, typography legibility, character consistency, visual artifacts).

**Done when:** you have named which checks belong in the 0-token preflight script and which checks require a multimodal reviewer.

## Six core rules

Every loop you design enforces all six rules. Each rule closes a real failure mode that breaks naive "generate and ask the model how it looks" setups.

### 1. Spec-first (single source of truth)

Write the target parameters into a structured spec file (such as `keys.json` for animation or `asset_spec.json` for images) before writing generator code. Generator scripts read every timing value, prompt clause, seed, and dimension from the spec rather than hardcoding them, because editing generator code to fix one beat or one image routinely breaks neighboring items. Give every independently checkable unit a stable `item_id` (such as `b2` or `card_02`).

### 2. Cheap-gate first (tiered filtering)

Filter outputs from cheapest to most expensive so slow renders and high-res model calls run only after coarse defects are gone:

1. **0-token preflight:** file exists, non-empty, exact dimensions/aspect ratio, duration/fps, black/blank frame check, valid links.
2. **Low-cost coarse pass:** keyframe stills, contact sheet, low-res motion pass, or draft preview to catch clipping, overlaps, missing elements, and gross timing.
3. **Full-cost fine pass:** full-resolution inspection, ROI crops (text, hands, faces), or high-fps local slices to verify polish.

### 3. Observability math (prove the reviewer can see the defect)

Models default to coarse sampling (for example, low video fps or downscaled image tiles) that hides the exact defect you want caught, producing confident false `SHIP` verdicts. Before choosing reviewer settings, verify numerically that the defect survives the inspection pipeline:

- **Temporal (video):** `sample_interval_frames = source_fps / review_fps`. Keep `sample_interval_frames <= min_defect_frames / 2` on the inspected clip or sliced segment (see `references/video-profile.md` for worked fps math).
- **Spatial (images):** verify effective pixels on the smallest critical detail (rendered text, fingers, eyes, logo). When full-frame downscaling shrinks critical detail below readable resolution, programmatically generate ROI zoom crops and side-by-side reference strips before calling the reviewer (see `references/image-gen-profile.md`).

Keep cost estimates provider-agnostic with symbolic variables (`units * tokens_per_unit * unit_price`) and verify exact token counts or API pricing against current official provider documentation before quoting dollar figures.

### 4. Strict verdict contract

A vague "looks great" cannot drive a loop, and naive string checks like `endswith("SHIP")` break on trailing periods, markdown bolding, or extra commentary. Require the reviewer to grade every `item_id` against the spec and terminate on a strict, machine-parseable verdict:

- Last non-empty line matches exact regex `^VERDICT:\s+(SHIP|FIX\s+\[[A-Za-z0-9_,\s-]+\])$` (or structured JSON matching a schema with `verdict`, `failed_ids`, and per-item `findings`).
- Treat any parse failure or unknown `item_id` as `PARSE_ERROR` (exit non-zero, escalate to human). Only an explicit, cleanly parsed `SHIP` with zero failing items passes the gate.
- For items with `checks.exact_text`, require the reviewer to transcribe visible text verbatim (`transcribed_text`) before grading so the runner can deterministically compare it against `exact_text` and override VLM false-positive `SHIP` verdicts.

### 5. Data-layer patch with SHIP preservation

When a review returns `FIX [id1, id2]`, apply the patch directly to the spec file and persist it to disk before the next round (never leave patch notes only in model chat output). Scope the next round strictly to failing `item_id`s:

- **Procedural pipelines (code-driven video/SVG/charts):** adjust numbers, curves, or props in the spec first; edit generator code only when the spec schema cannot express the fix. Re-render or slice-inspect only the failing segment.
- **Stochastic pipelines (AI image generation, generative video):** follow the L1 -> L2 -> L3 localized patch ladder in `references/image-gen-profile.md` or `references/video-profile.md` so passing items stay untouched and repeated failures escalate cleanly.
- **Preserve passing work:** track `locked_shipped` across rounds and persist item spec hashes across runs; assert after every patch that locked items are unchanged so already-`SHIP`ped items are never mutated or regenerated unless the user edits their spec.

### 6. Hard ceiling and safe abort

Cap loops at **3 rounds** by default (configurable via `--max-rounds`). Persist a spec snapshot per round (`spec.r1.json`, `spec.r2.json`, ...) and append every round's findings and applied diffs to `review.md`.

- **Tiered reasoning (optional):** when the chosen model exposes a reasoning-effort control, use higher effort on round 1 and medium/lighter effort on targeted fix rounds; omit `reasoning` from the spec when unsupported.
- **No-progress halt:** if two consecutive rounds fail with the exact same `failed_ids` and no measurable improvement, stop early and hand off to a human rather than burning another round.
- **Export gate:** run downstream export, publishing, or web delivery only after a verified `SHIP`. Reaching the round ceiling or hitting a halt condition writes a human-handoff summary to `review.md` and exits non-zero, skipping final export completely.

## Workflow: scaffolding a concrete loop

Follow these steps in order when applying this skill to a user's pipeline:

1. **Audit the pipeline and pick the profile.** Identify generator tool/provider, output modality, target failure modes, and what can run in 0-token preflight. Load the matching profile from `references/`.
   *Done when:* preflight checks, perceptual checks, and observability math (fps or crop dimensions) are concrete numbers.
2. **Generate the spec file (`spec.json` / `keys.json` / `asset_spec.json`).** Include global constraints, per-item `item_id` entries, and deterministic parameters (seeds, dimensions, frame numbers, expected text).
   *Done when:* every acceptance check maps to a field in the spec and generator code reads from it.
3. **Generate the review prompt (`review_prompt.md`).** Embed the rubric, explicit defect checklist for the domain, per-`item_id` reporting fields, and the exact `VERDICT:` line contract.
   *Done when:* every item in the spec is graded individually and output ends with the exact parseable verdict format.
4. **Generate the loop runner (`review_loop.py` or shell wrapper).** Start from `templates/review_loop.template.py` and wire provider-agnostic adapters: `generate_items`, `preflight_check`, `prepare_review_artifacts`, `judge_items`, `apply_patch` (writes updated spec to disk), and `export_final` (gated on `SHIP`).
   *Done when:* the script enforces `max_rounds=3`, locks `SHIP`ped items, persists per-round snapshots + `review.md`, halts on parse errors or repeated identical failures, and exits non-zero without exporting on failure.
5. **Dry-run all three paths.** Verify on a small fixture or mock reviewer: (a) clean pass returns `SHIP` and runs export, (b) injected defect returns `FIX [id]`, writes back spec, re-runs only the failing id, preserves passing items, and then `SHIP`s, and (c) unfixable defect halts at round 3 with non-zero exit and skips export.
   *Done when:* actual stdout, `review.md`, and exit codes confirm all three paths.
