#!/usr/bin/env python3
"""Single-voice documentary narrator generator using Chatterbox TTS.

Uses one voice (built-in default or cloned from --ref) and lower default
exaggeration/temperature for a steady documentary narration style.

Output: a single .wav file in output/.
"""

import argparse
import json
import os
import re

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


NARRATOR = "NARRATOR"
LINE_RE = re.compile(r"^(?:NARRATOR:[ \t]*)?(.*)$")
HOOK_RE = re.compile(r"^HOOK:[ \t]*(.*)$")
EXPR_RE = re.compile(r"^\[expr:([0-9]*\.?[0-9]+)\]\s*(.*)$")

DEFAULT_EXAGGERATION = 0.25
DEFAULT_TEMPERATURE = 0.65

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")


def log(level: str, msg: str) -> None:
    print(f"[{level}] {msg}")


def sanitize_filename(text: str) -> str:
    text = text.strip().replace(" ", "-")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    return "".join(c for c in text if c in allowed)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Chatterbox-TTS single-voice documentary generator")
    p.add_argument("--ref", default=None, help="Reference wav to clone the narrator voice")
    p.add_argument("--device", default="cpu")
    p.add_argument("--exaggeration", type=float, default=DEFAULT_EXAGGERATION)
    p.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE)
    p.add_argument("--input-file", default="input/script.json", help="Path to input JSON file")
    return p.parse_args()


def validate_assets(ref: str | None) -> None:
    if ref and not os.path.isfile(ref):
        log("ERROR", f"Reference audio not found: {ref}")
        raise SystemExit(1)


def _run_documentary_generation(
    script_lines: list[str],
    script_hook: str | None,
    output_basename: str | None,
    args: argparse.Namespace,
    model: ChatterboxTTS,
    sr: int,
) -> str | None:
    segs: list[torch.Tensor] = []
    # Slightly longer pause between narration lines than conversational turn-taking.
    gap = torch.zeros(int(sr * 0.5)).unsqueeze(0)
    idx = 0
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
            continue
        text = m.group(1)
        expr_m = EXPR_RE.match(text)
        if expr_m:
            try:
                expr_value = max(0.0, min(1.0, float(expr_m.group(1))))
            except ValueError:
                expr_value = args.exaggeration
            text = expr_m.group(2)
        else:
            expr_value = args.exaggeration

        if not text.strip():
            continue

        wav = model.generate(
            text,
            audio_prompt_path=args.ref,
            exaggeration=expr_value,
            temperature=args.temperature,
        )

        if segs:
            segs.append(gap)
            duration += gap.shape[1] / sr

        segs.append(wav)
        duration += wav.shape[1] / sr
        idx += 1
        label = os.path.basename(args.ref) if args.ref else "default"
        log("INFO", f"Segment {idx} ({NARRATOR}/{label}) written")

    if idx == 0:
        log("ERROR", "No valid narration segments found")
        return None

    base_name = output_basename or (sanitize_filename(script_hook) if script_hook else "documentary")
    audio_output = os.path.join(OUTPUT_DIR, f"{base_name}.wav")

    combined = torch.cat(segs, dim=1)
    torchaudio.save(audio_output, combined.cpu(), sr)

    log("INFO", f"Audio ready: {audio_output} (segments={idx}, duration={duration:.1f}s)")
    return audio_output


def main() -> None:
    args = parse_args()
    validate_assets(args.ref)

    input_path = args.input_file
    if not os.path.isfile(input_path):
        log("ERROR", f"Input file not found: {input_path}")
        raise SystemExit(1)
    with open(input_path, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as exc:
            log("ERROR", f"Invalid JSON in input file: {exc}")
            raise SystemExit(1)
    if not isinstance(data, dict):
        log("ERROR", "Input file must contain a JSON object")
        raise SystemExit(1)

    hook = data.get("hook") or ""
    script_lines = data.get("script", [])
    if not isinstance(script_lines, list) or not script_lines:
        log("ERROR", "Input JSON must contain a non-empty 'script' array")
        raise SystemExit(1)

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    log("INFO", f"Loading Chatterbox on device={args.device}")
    model = ChatterboxTTS.from_pretrained(device=args.device)
    sr = model.sr

    base_name = sanitize_filename(hook) if hook else "documentary"
    log("INFO", f"Generating: {base_name}")
    _run_documentary_generation(script_lines, hook, base_name, args, model, sr)


if __name__ == "__main__":
    main()
