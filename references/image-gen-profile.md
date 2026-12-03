# AI Image Generation Profile

Read this profile when building a self-review loop for AI image generation batches (product visuals, character sheets, posters, UI illustrations, ComfyUI/Flux/Nano Banana/OpenAI Image pipelines) or automated visual layout cards.

## 1. Spec schema essentials (`asset_spec.json`)

Every image in the batch gets a stable `item_id` and explicit verifiable criteria:

- **Global fields:** `aspect_ratio`, `target_resolution` (`[width, height]`), `style_anchors` (palette hexes, lighting, framing), `reference_images` (character or brand sheet paths), `roi_targets` (regions that need zoom inspection, such as `text`, `face`, `hands`, `logo`).
- **Per-image fields (`item_id`, matching `templates/spec.template.json`):**
  - `output_path` and optional runtime `status` (`pending` | `ship` | `fix`).
  - `params`: `prompt` (structured clauses: subject, action, composition, background, style), `negative_prompt`, `width`, `height`, `seed`, `steps`, `cfg` / provider generation params, `reference_id`.
  - `checks`: `exact_text` (exact string that must appear legibly, or `null` if no text is allowed; read by `enforce_exact_text_gate()`), `must_include` (countable objects/traits), and `must_avoid` (watermarks, extra fingers, cropped heads, borders).

## 2. Cheap-gate sequence for AI images

1. **0-token preflight (deterministic Python / Pillow / ImageMagick):**
   - File exists, decodable image, exact `width x height` and aspect ratio, expected color mode (RGB/RGBA).
   - Blank/solid-color detection (low pixel variance) and accidental border/letterbox detection.
   - If the pipeline uses deterministic text/logo overlay, verify overlay bounding boxes stay inside safe margins before calling any VLM.
2. **Coarse batch pass (optional contact sheet for large batches):**
   - For batches >= 4 images, generate a numbered contact sheet with `item_id` labels to catch obvious composition, framing, or missing-subject errors cheaply.
   - Never rely on a contact sheet alone to approve text spelling, hands, or facial likeness.
3. **Fine inspection pass (native + ROI crops + reference strip):**
   - Inspect each candidate individually with:
     - The full image at high/native resolution (for composition, lighting, global artifacts).
     - Automated **ROI crops** zoomed into high-risk regions (text banners, faces, hands, product labels) so downscaling cannot mask spelling typos or extra fingers.
     - A **side-by-side reference strip** `[reference | candidate]` whenever character, product, or brand style consistency is in the spec.

## 3. Observability math for images

Multimodal models resize large images into fixed patch grids (often downscaling the long edge or compressing tiles). Verify spatial readability numerically before calling the judge:

```text
effective_scale = min(1.0, judge_max_edge_px / max(image_width, image_height))
effective_detail_px = detail_height_px * effective_scale
```

- Rule of thumb: keep critical rendered text at `effective_detail_px >= 20 px` and faces/hands at `>= 96 px` in the image actually sent to the reviewer.
- When `effective_detail_px` falls below threshold, crop that region from the full-resolution image and pass the crop alongside the full frame. Sending only a 4x4 contact sheet for text-heavy posters guarantees missed typos.

## 4. Review rubric checklist (AI images)

Grade every `item_id` against the spec:

- **Exact text accuracy (blind transcription + deterministic override):** require the reviewer to transcribe every visible word from the text ROI crop verbatim into `transcribed_text` *before* comparing against `exact_text` or assigning `status`. VLMs shown the target string up front suffer from confirmation bias and rubber-stamp misspelled headlines as `SHIP`; having the runner deterministically compare `transcribed_text == exact_text` catches swapped letters, garbled glyphs, duplicate words, or clipped edges even when the VLM tries to approve.
- **Subject & anatomy:** hand/finger count, eye alignment, object count against `must_include`, no fused limbs or floating artifacts.
- **Consistency:** facial identity, outfit, product geometry, and color palette match the side-by-side reference.
- **Framing & cleanliness:** subject not awkwardly cropped at borders, clean margins, no unwanted watermarks/text/artifacts from `must_avoid`.

## 5. Localized patch ladder (AI images)

Stochastic generators drift when you rewrite the entire prompt or re-roll the whole batch. Always preserve every `item_id` already marked `SHIP` and patch only `FIX` items by climbing this ladder:

- **L1 — Targeted spec/prompt patch (keep seed or anchor):**
  - Edit only the specific prompt clause tied to the defect (add explicit spatial cue, strengthen `negative_prompt`, adjust CFG/weight), write the updated spec to disk, and regenerate only failing `item_id`s.
- **L2 — Localized regen / inpaint / seed swap:**
  - When composition is good but one region failed (hands, face, small prop), use masked inpainting or image-to-image anchored on the current output instead of full re-roll.
  - When global layout failed (wrong pose, severe clipping), change `seed` for that `item_id` only while keeping all `SHIP`ped items locked.
- **L3 — Strategy switch or human handoff:**
  - If an `item_id` fails the same defect twice (especially dense or non-Latin typography, exact logos, or strict multi-character poses), stop re-rolling. Switch to a deterministic hybrid path (generate a text-free base image and composite typography/logos programmatically) or halt and hand off the best candidate + `review.md` to a human.
