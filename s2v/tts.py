import gc
import json
import re
from pathlib import Path

import torch
import torchaudio
import perth
from chatterbox.tts import ChatterboxTTS


PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_DIR = PROJECT_ROOT / "input"
OUTPUT_DIR = PROJECT_ROOT / "output"

DEVICE = "cpu"
EXAGGERATION = 0.5
TEMPERATURE = 0.8
GAP = 0.35

WIDTH = 1080
HEIGHT = 1920
FPS = 30


class _NoWatermarker:
    def apply_watermark(self, wav, sample_rate=None, **kwargs):
        return wav


if getattr(perth, "PerthImplicitWatermarker", None) is None:
    perth.PerthImplicitWatermarker = _NoWatermarker


def log(level, message):
    print(f"[{level}] {message}")


def sanitize_filename(text):
    text = text.strip().replace(" ", "-")
    return re.sub(r"[^A-Za-z0-9_-]", "", text) or "documentary"


def find_script():
    scripts = sorted(INPUT_DIR.glob("*.json"))

    if not scripts:
        raise SystemExit("[ERROR] No script JSON found in input/")

    if len(scripts) > 1:
        raise SystemExit(
            "[ERROR] Multiple JSON files found in input/. "
            "Keep only one script JSON."
        )

    return scripts[0].resolve()


def normalize_script_item(item):
    if isinstance(item, str):
        match = re.match(
            r"^\[expr:([0-9]*\.?[0-9]+)\]\s*(.*)$",
            item.strip()
        )

        if match:
            return (
                match.group(2).strip(),
                max(0.0, min(1.0, float(match.group(1)))),
                {"type": "broll", "asset": ""}
            )

        return item.strip(), EXAGGERATION, {
            "type": "broll",
            "asset": ""
        }

    if not isinstance(item, dict):
        raise ValueError("Each script item must be a string or an object")

    raw_text = str(item.get("text", "")).strip()
    exaggeration = item.get("exaggeration", EXAGGERATION)

    # Support inline [expr:0.X] if present even on dict items.
    match = re.match(r"^\[expr:([0-9]*\.?[0-9]+)\]\s*(.*)$", raw_text)
    if match:
        if "exaggeration" not in item:
            exaggeration = float(match.group(1))
        raw_text = match.group(2).strip()

    exaggeration = max(0.0, min(1.0, float(exaggeration)))

    raw_scene = item.get("scene")
    if isinstance(raw_scene, str):
        asset = raw_scene.strip()
        scene = {"type": "broll", "asset": asset}
    elif isinstance(raw_scene, dict):
        asset = str(raw_scene.get("asset", "")).strip()
        scene = {"type": "broll", "asset": asset}
    elif raw_scene is None:
        scene = {"type": "broll", "asset": ""}
    else:
        raise ValueError("'scene' must be an object, string, or null")

    return raw_text, exaggeration, scene


def run():
    input_path = find_script()

    log("INFO", f"Script: {input_path.name}")

    try:
        data = json.loads(input_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[ERROR] Invalid JSON: {exc}")

    if not isinstance(data, dict):
        raise SystemExit("[ERROR] Input JSON must be an object")

    raw_script = data.get("script")

    if not isinstance(raw_script, list) or not raw_script:
        raise SystemExit("[ERROR] Input JSON needs a non-empty 'script' array")

    ref = data.get("ref")

    if ref:
        ref_path = Path(ref)

        if not ref_path.is_absolute():
            ref_path = (input_path.parent / ref_path).resolve()

        if not ref_path.is_file():
            raise SystemExit(f"[ERROR] Reference audio not found: {ref_path}")

        ref = str(ref_path)

    hook = data.get("hook", "documentary")
    project = sanitize_filename(hook)

    project_dir = OUTPUT_DIR / project
    segment_dir = project_dir / "segments"
    segment_dir.mkdir(parents=True, exist_ok=True)

    log("INFO", f"Loading Chatterbox on device={DEVICE}")

    model = ChatterboxTTS.from_pretrained(device=DEVICE)
    sample_rate = model.sr

    manifest = {
        "hook": hook,
        "format": data.get("format", "vertical"),
        "width": WIDTH,
        "height": HEIGHT,
        "fps": FPS,
        "sample_rate": sample_rate,
        "gap": GAP,
        "input_file": str(input_path),
        "ref": ref,
        "scenes": []
    }

    audio_parts = []
    total_audio_duration = 0.0

    valid_items = [
        item for item in raw_script
        if (
            isinstance(item, str) and item.strip()
        ) or (
            isinstance(item, dict) and str(item.get("text", "")).strip()
        )
    ]

    for index, item in enumerate(valid_items, start=1):
        text, line_exaggeration, scene = normalize_script_item(item)

        log("INFO", f"Generating segment {index}: {text[:72]}")

        wav = model.generate(
            text,
            audio_prompt_path=ref,
            exaggeration=line_exaggeration,
            temperature=TEMPERATURE,
        )

        if wav.ndim == 1:
            wav = wav.unsqueeze(0)

        if wav.ndim != 2:
            raise RuntimeError(
                f"Unexpected waveform shape for segment {index}: {tuple(wav.shape)}"
            )

        duration = wav.shape[1] / sample_rate
        wav_path = segment_dir / f"{index:03d}.wav"

        torchaudio.save(
            str(wav_path),
            wav.detach().cpu(),
            sample_rate
        )

        asset = scene.get("asset", "")

        if asset and not Path(asset).is_absolute():
            scene["asset"] = str(
                (input_path.parent / asset).resolve()
            )

        manifest["scenes"].append({
            "index": index,
            "text": text,
            "audio": str(wav_path.resolve()),
            "audio_duration": duration,
            "exaggeration": line_exaggeration,
            "scene": scene
        })

        audio_parts.append(wav.detach().cpu())
        total_audio_duration += duration

        if index < len(valid_items) and GAP > 0:
            silence = torch.zeros(
                (wav.shape[0], int(sample_rate * GAP))
            )

            audio_parts.append(silence)
            total_audio_duration += GAP

    if not manifest["scenes"]:
        raise SystemExit("[ERROR] No valid narration segments found")

    combined_audio = torch.cat(audio_parts, dim=1)
    narration_path = project_dir / "narration.wav"

    torchaudio.save(
        str(narration_path),
        combined_audio,
        sample_rate
    )

    manifest["narration"] = str(narration_path.resolve())
    manifest["estimated_duration"] = total_audio_duration

    manifest_path = project_dir / "manifest.json"

    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    log("INFO", f"Narration: {narration_path}")
    log("INFO", f"Manifest: {manifest_path}")
    log(
        "INFO",
        f"Segments: {len(manifest['scenes'])}; "
        f"duration: {total_audio_duration:.1f}s"
    )

    del model
    gc.collect()

    return manifest_path
