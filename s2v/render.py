#!/usr/bin/env python3
"""Render stage: manifest.json -> per-scene clips -> picture.mp4 -> documentary.mp4.

Not a CLI. `python -m s2v` calls run() at the end of narration, and
`python -m s2v render <manifest>` calls it to re-render without the TTS model.
"""

import json
import shutil
import subprocess
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

WIDTH = 1080
HEIGHT = 1920
FPS = 30


def _ffmpeg(cmd):
    print("[FFMPEG]", " ".join(str(x) for x in cmd))
    subprocess.run(cmd, check=True)


def render_fallback(output, duration):
    """Render a simple dark fallback when a B-roll asset is missing."""
    print("[WARNING] Using fallback visual.")

    _ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"color=c=0x101827:s={WIDTH}x{HEIGHT}:r={FPS}:d={duration}",
        "-t", str(duration),
        "-an",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        str(output),
    ])


def render_broll(asset, output, duration):
    """Render one image or video as a vertical B-roll scene."""

    if not asset:
        print("[WARNING] Scene has no asset.")
        render_fallback(output, duration)
        return

    asset = Path(asset)

    if not asset.is_file():
        print(f"[WARNING] B-roll asset missing: {asset}")
        render_fallback(output, duration)
        return

    is_image = asset.suffix.lower() in IMAGE_EXTS

    cmd = ["ffmpeg", "-y"]

    if is_image:
        cmd += [
            "-loop", "1",
            "-framerate", str(FPS),
            "-i", str(asset),
        ]

        vf = (
            f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},"
            f"zoompan=z='min(zoom+0.0008,1.12)':d=1:"
            f"x='iw/2-(iw/zoom/2)':"
            f"y='ih/2-(ih/zoom/2)':"
            f"s={WIDTH}x{HEIGHT}:fps={FPS},"
            f"trim=duration={duration},"
            "setpts=PTS-STARTPTS"
        )

    else:
        cmd += [
            "-stream_loop", "-1",
            "-i", str(asset),
        ]

        vf = (
            f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},"
            f"fps={FPS},"
            f"trim=duration={duration},"
            "setpts=PTS-STARTPTS"
        )

    cmd += [
        "-vf", vf,
        "-t", str(duration),
        "-an",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        str(output),
    ]

    _ffmpeg(cmd)


def run(manifest_path, output=None):
    """Render every scene from a manifest and mux the narration.

    Returns the path to the final video.
    """
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8")
    )

    gap = float(manifest.get("gap", 0.35))
    scenes = manifest["scenes"]

    project_dir = manifest_path.parent
    render_dir = project_dir / "rendered_scenes"
    render_dir.mkdir(parents=True, exist_ok=True)

    if not shutil.which("ffmpeg"):
        raise SystemExit("FFmpeg is not installed or not on PATH.")

    # Drop clips from an earlier, longer run so nothing stale is concatenated.
    for stale in render_dir.glob("*.mp4"):
        stale.unlink()

    rendered = []

    for i, item in enumerate(scenes):
        duration = float(item["audio_duration"])

        # Keep the visual running during narration gaps.
        if i < len(scenes) - 1:
            duration += gap

        scene = item.get("scene") or {}
        asset = scene.get("asset")

        # Resolve relative paths against the manifest directory.
        if asset and not Path(asset).is_absolute():
            asset = project_dir / asset

        output_scene = render_dir / f"{i + 1:03d}.mp4"

        print(
            f"\n[SCENE {i + 1}/{len(scenes)}] "
            f"{asset or 'Missing asset'} ({duration:.2f}s)"
        )

        render_broll(asset, output_scene, duration)
        rendered.append(output_scene)

    if not rendered:
        raise SystemExit("No scenes found in manifest.")

    concat_file = render_dir / "concat.txt"

    def escape_concat_path(path):
        return str(path).replace("'", "'\\''")

    concat_file.write_text(
        "".join(
            f"file '{escape_concat_path(path)}'\n"
            for path in rendered
        ),
        encoding="utf-8",
    )

    silent_video = project_dir / "picture.mp4"

    _ffmpeg([
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_file),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "19",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        "-an",
        str(silent_video),
    ])

    narration = Path(manifest["narration"])

    if not narration.is_absolute():
        narration = (project_dir / narration).resolve()

    # Manifests record absolute audio paths, so a moved/renamed project leaves
    # them stale. Fall back to the copy beside the manifest.
    if not narration.is_file():
        candidate = project_dir / "narration.wav"
        if candidate.is_file():
            print(f"[WARNING] Stale narration path {narration}, using {candidate}")
            narration = candidate
        else:
            raise SystemExit(f"[ERROR] Narration audio not found: {narration}")

    output = (
        Path(output).resolve()
        if output
        else project_dir / "documentary.mp4"
    )

    output.parent.mkdir(parents=True, exist_ok=True)

    _ffmpeg([
        "ffmpeg", "-y",
        "-i", str(silent_video),
        "-i", str(narration),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        "-movflags", "+faststart",
        str(output),
    ])

    print(f"\n[DONE] Video: {output}")
    return output



