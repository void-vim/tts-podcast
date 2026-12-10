#!/usr/bin/env python3
"""Two-person podcast generator using Chatterbox TTS.

Chatterbox has a single built-in expressive voice. To get two distinct speakers,
pass --ref-a / --ref-b with short reference clips to clone each voice. With no
references, both speakers use the built-in default voice.

Output: a single .wav file per batch item in output/.
"""

import argparse
import json
import os
import re
import time

import torch
import torchaudio

import perth
from chatterbox.tts import ChatterboxTTS


class _NoWatermarker:
    """Fallback when perth's implicit watermarker is unavailable (e.g. no pkg_resources)."""

    def apply_watermark(self, wav, sample_rate=None, **kwargs):
        return wav


if getattr(perth, "PerthImplicitWatermarker", None) is None:
    perth.PerthImplicitWatermarker = _NoWatermarker


# Hardcoded two-person conversation: exactly these speakers.
SPEAKER_A = "HOST"
SPEAKER_B = "GUEST"
LINE_RE = re.compile(r"^([A-Za-z]+):[ \t]*(.*)$")
HOOK_RE = re.compile(r"^HOOK:[ \t]*(.*)$")
EXPR_RE = re.compile(r"^\[expr:([0-9]*\.?[0-9]+)\]\s*(.*)$")

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")


def log(level: str, msg: str) -> None:
    print(f"[{level}] {msg}")


def sanitize_filename(text: str) -> str:
    text = text.strip().replace(" ", "-")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    return "".join(c for c in text if c in allowed)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Chatterbox-TTS two-person podcast generator")
    p.add_argument("--ref-a", default=None, help="Reference wav to clone HOST's voice")
    p.add_argument("--ref-b", default=None, help="Reference wav to clone GUEST's voice")
    p.add_argument("--device", default="cpu")
    p.add_argument("--exaggeration", type=float, default=0.5)
    p.add_argument("--temperature", type=float, default=0.8)
    p.add_argument("--batch-file", default="input/batch.json", help="Path to batch JSON file")
    return p.parse_args()


def resolve_ref(speaker: str, ref_a: str | None, ref_b: str | None) -> str | None:
    if speaker == SPEAKER_A:
        return ref_a
    if speaker == SPEAKER_B:
        return ref_b
    return None


def validate_assets(ref_a: str | None, ref_b: str | None) -> None:
    for path in (ref_a, ref_b):
        if path and not os.path.isfile(path):
            log("ERROR", f"Reference audio not found: {path}")
            raise SystemExit(1)


def _run_podcast_generation(
    script_lines: list[str],
    script_hook: str | None,
    output_basename: str | None,
    args: argparse.Namespace,
    model: ChatterboxTTS,
    sr: int,
) -> str | None:
    segs: list[torch.Tensor] = []
    gap = torch.zeros(int(sr * 0.35)).unsqueeze(0)
    idx = 0
    skipped = 0
    duration = 0.0

    for raw in script_lines:
        line = raw.rstrip("\n")
        if not line.strip():
            continue
        hook_m = HOOK_RE.match(line)
        if hook_m:
            if not script_hook:
                script_hook = hook_m.group(1).strip()
            continue
        m = LINE_RE.match(line)
        if not m:
            log("WARN", f"Skipping unparsed line: {line}")
            skipped += 1
            continue
        speaker, text = m.group(1), m.group(2)
        expr_m = EXPR_RE.match(text)
        if expr_m:
            try:
                expr_value = max(0.0, min(1.0, float(expr_m.group(1))))
            except ValueError:
                expr_value = 0.5
            text = expr_m.group(2)
        else:
            expr_value = 0.5
        if speaker not in (SPEAKER_A, SPEAKER_B):
            log("WARN", f"Unknown speaker '{speaker}', skipping line")
            skipped += 1
            continue
        if not text.strip():
            continue

        ref = resolve_ref(speaker, args.ref_a, args.ref_b)
        wav = model.generate(
            text,
            audio_prompt_path=ref,
            exaggeration=expr_value,
            temperature=args.temperature,
        )

        if segs:
            segs.append(gap)
            duration += gap.shape[1] / sr

        segs.append(wav)
        duration += wav.shape[1] / sr
        idx += 1
        label = os.path.basename(ref) if ref else "default"
        log("INFO", f"Segment {idx} ({speaker}/{label}) written")

    if idx == 0:
        log("ERROR", "No valid dialogue segments found")
        return None

    base_name = output_basename or (sanitize_filename(script_hook) if script_hook else "podcast")
    audio_output = os.path.join(OUTPUT_DIR, f"{base_name}.wav")

    combined = torch.cat(segs, dim=1)
    torchaudio.save(audio_output, combined.cpu(), sr)

    log("INFO", f"Audio ready: {audio_output} "
                f"(segments={idx}, skipped={skipped}, duration={duration:.1f}s)")
    return audio_output


def main() -> None:
    args = parse_args()
    validate_assets(args.ref_a, args.ref_b)

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    log("INFO", f"Loading Chatterbox on device={args.device}")
    model = ChatterboxTTS.from_pretrained(device=args.device)
    sr = model.sr

    batch_path = args.batch_file
    if not os.path.isfile(batch_path):
        log("ERROR", f"Batch file not found: {batch_path}")
        raise SystemExit(1)
    with open(batch_path, encoding="utf-8") as fh:
        try:
            batch_items = json.load(fh)
        except json.JSONDecodeError as exc:
            log("ERROR", f"Invalid JSON in batch file: {exc}")
            raise SystemExit(1)
    if not isinstance(batch_items, list):
        log("ERROR", "Batch file must contain a JSON array")
        raise SystemExit(1)

    total = len(batch_items)
    for i, item in enumerate(batch_items):
        if not isinstance(item, dict):
            log("WARN", f"Skipping non-object batch item at index {i}")
            continue
        hook = item.get("hook") or ""
        script_lines = item.get("script", [])
        if not isinstance(script_lines, list) or not script_lines:
            log("WARN", f"Skipping batch item {i+1}: empty or missing script")
            continue

        base_name = sanitize_filename(hook) if hook else f"batch_{i+1}"
        log("INFO", f"Batch item {i+1}/{total}: {base_name}")

        _run_podcast_generation(script_lines, hook, base_name, args, model, sr)

        if i < total - 1:
            log("INFO", "Waiting 90s before next batch item...")
            time.sleep(90)


if __name__ == "__main__":
    main()
