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
TRANSITION_SEC = 0.35


def _ffmpeg(cmd):
    print("[INFO] FFMPEG:", " ".join(str(x) for x in cmd))
    subprocess.run(cmd, check=True)


def _image_filter_complex(duration, scene_index):
    """Fit full image inside 9:16 over a blurred background with subtle motion."""
    frames = max(1, int(round(duration * FPS)))
    mode = scene_index % 2

    if mode == 0:
        z_expr = f"1+0.08*(on/{frames})"
    else:
        z_expr = f"1.08-0.08*(on/{frames})"

    return (
        f"[0:v]split=2[bg_src][fg_src];"
        f"[bg_src]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{HEIGHT},"
        f"boxblur=25:5,"
        f"eq=brightness=-0.12,"
        f"fps={FPS},"
        f"trim=duration={duration},"
        f"setpts=PTS-STARTPTS[bg];"
        f"[fg_src]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black@0,"
        f"format=rgba,"
        f"scale=2160:-1,"
        f"zoompan=z='{z_expr}':d=1:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"s={WIDTH}x{HEIGHT}:fps={FPS},"
        f"trim=duration={duration},"
        f"setpts=PTS-STARTPTS[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2:format=auto[vout]"
    )


def _video_filter_complex(duration):
    """Fit full video inside 9:16 over a blurred background without cropping."""
    return (
        f"[0:v]split=2[bg_src][fg_src];"
        f"[bg_src]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{HEIGHT},"
        f"boxblur=25:5,"
        f"eq=brightness=-0.12,"
        f"fps={FPS},"
        f"trim=duration={duration},"
        f"setpts=PTS-STARTPTS[bg];"
        f"[fg_src]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
        f"fps={FPS},"
        f"trim=duration={duration},"
        f"setpts=PTS-STARTPTS[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2[vout]"
    )


def render_fallback(output, duration):
    """Render a simple dark fallback when a B-roll asset is missing."""
    print("[WARN] Using fallback visual.")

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


def render_broll(asset, output, duration, scene_index=0):
    """Render one image or video fitted inside a 9:16 frame without cropping."""
    if not asset:
        print("[WARN] Scene has no asset.")
        render_fallback(output, duration)
        return

    asset = Path(asset)

    if not asset.is_file():
        print(f"[WARN] B-roll asset missing: {asset}")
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
        fc = _image_filter_complex(duration, scene_index)
    else:
        cmd += [
            "-stream_loop", "-1",
            "-i", str(asset),
        ]
        fc = _video_filter_complex(duration)

    cmd += [
        "-filter_complex", fc,
        "-map", "[vout]",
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


def _concat_with_xfade(clips, durations, output, transition_sec=TRANSITION_SEC):
    """Join clips with smooth crossfades while preserving timeline offsets."""
    if len(clips) == 1:
        shutil.copy2(clips[0], output)
        return

    cmd = ["ffmpeg", "-y"]
    for clip in clips:
        cmd += ["-i", str(clip)]

    filter_parts = []
    prev_label = "[0:v]"
    offset = durations[0] - transition_sec

    for i in range(1, len(clips)):
        out_label = f"[v{i}]" if i < len(clips) - 1 else "[vout]"
        filter_parts.append(
            f"{prev_label}[{i}:v]"
            f"xfade=transition=fade:duration={transition_sec:.3f}:offset={offset:.3f}"
            f"{out_label}"
        )
        prev_label = out_label
        offset += durations[i] - transition_sec

    cmd += [
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "19",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        "-an",
        str(output),
    ]
    _ffmpeg(cmd)


def run(manifest_path, output=None):
    """Render every scene from a manifest and mux the narration.

    Returns the path to the final video.
    """
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    gap = float(manifest.get("gap", 0.35))
    scenes = manifest["scenes"]

    project_dir = manifest_path.parent
    render_dir = project_dir / "rendered_scenes"
    render_dir.mkdir(parents=True, exist_ok=True)

    if not shutil.which("ffmpeg"):
        raise SystemExit("[ERROR] FFmpeg is not installed or not on PATH.")

    for stale in render_dir.glob("*.mp4"):
        stale.unlink()

    rendered = []
    durations = []

    for i, item in enumerate(scenes):
        duration = float(item["audio_duration"])
        if i < len(scenes) - 1:
            duration += gap

        clip_duration = duration + (TRANSITION_SEC if i < len(scenes) - 1 else 0.0)

        scene = item.get("scene") or {}
        asset = scene.get("asset")

        if asset and not Path(asset).is_absolute():
            asset = project_dir / asset

        output_scene = render_dir / f"{i + 1:03d}.mp4"

        print(f"[INFO] [SCENE {i + 1}/{len(scenes)}] {asset or 'Missing asset'} ({clip_duration:.2f}s)")

        render_broll(asset, output_scene, clip_duration, scene_index=i)
        rendered.append(output_scene)
        durations.append(clip_duration)

    if not rendered:
        raise SystemExit("[ERROR] No scenes found in manifest.")

    silent_video = project_dir / "picture.mp4"
    _concat_with_xfade(rendered, durations, silent_video, transition_sec=TRANSITION_SEC)

    narration = Path(manifest["narration"])
    if not narration.is_absolute():
        narration = (project_dir / narration).resolve()

    if not narration.is_file():
        candidate = project_dir / "narration.wav"
        if candidate.is_file():
            print(f"[WARN] Stale narration path {narration}, using {candidate}")
            narration = candidate
        else:
            raise SystemExit(f"[ERROR] Narration audio not found: {narration}")

    output = Path(output).resolve() if output else project_dir / "documentary.mp4"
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

    print(f"[INFO] Done video: {output}")
    return output
