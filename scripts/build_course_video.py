"""Assemble narrated 1080p MP4 showcase video from exported PPT slide PNGs + edge-tts voiceover."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PPT_DIR = ROOT / "期末作业交付" / "03_答辩PPT"
SLIDES_PNG_DIR = PPT_DIR / "_slides_png"
OUT_VIDEO_DIR = ROOT / "期末作业交付" / "04_项目介绍视频"
WORK_DIR = OUT_VIDEO_DIR / "_build"
OUT_MP4 = OUT_VIDEO_DIR / "TraceCode_项目介绍视频.mp4"

VOICE = "zh-CN-YunxiNeural"


def _probe_duration(media_path: Path) -> float:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(media_path),
        ],
        capture_output=True, text=True, check=True,
    )
    return float(res.stdout.strip())


def main() -> int:
    OUT_VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    script_items = json.loads((PPT_DIR / "_script.json").read_text(encoding="utf-8"))
    # Include the 14 main slides only (exclude 14.1/14.2 backup appendix)
    main_items = [it for it in script_items if "." not in str(it["page"])]
    pngs = sorted(SLIDES_PNG_DIR.glob("Slide*.PNG")) + sorted(SLIDES_PNG_DIR.glob("Slide*.png"))
    # Deduplicate case-insensitively and sort numerically by Slide<N>
    uniq: dict[int, Path] = {}
    import re
    for p in pngs:
        m = re.search(r"(\d+)", p.stem)
        if m:
            uniq[int(m.group(1))] = p
    ordered_pngs = [uniq[k] for k in sorted(uniq)][: len(main_items)]
    if len(ordered_pngs) < len(main_items):
        raise RuntimeError(f"Expected {len(main_items)} slide PNGs, found {len(ordered_pngs)} in {SLIDES_PNG_DIR}")

    segments: list[Path] = []
    for idx, (item, img) in enumerate(zip(main_items, ordered_pngs), start=1):
        mp3 = WORK_DIR / f"seg_{idx:02d}.mp3"
        seg_mp4 = WORK_DIR / f"seg_{idx:02d}.mp4"
        text = item["speech"].strip()

        # Synthesize Chinese neural voiceover via edge-tts CLI
        subprocess.run(
            ["edge-tts", "--voice", VOICE, "--rate=+6%", "--text", text, "--write-media", str(mp3)],
            check=True,
        )
        dur = _probe_duration(mp3) + 0.45

        # Render static 1920x1080 H.264 segment with slight fade-in/out & AAC audio
        fade_out_start = max(0.2, dur - 0.35)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loop", "1", "-i", str(img), "-i", str(mp3),
                "-t", f"{dur:.3f}",
                "-vf",
                f"scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=#F6F4EF,"
                f"fade=t=in:st=0:d=0.25,fade=t=out:st={fade_out_start:.3f}:d=0.30,format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "24",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                "-shortest",
                str(seg_mp4),
            ],
            capture_output=True, check=True,
        )
        segments.append(seg_mp4)
        print(f"  [seg {idx:02d}/{len(main_items)}] {dur:.1f}s -> {seg_mp4.name}", flush=True)

    concat_txt = WORK_DIR / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{s.as_posix()}'" for s in segments) + "\n", encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
            str(OUT_MP4),
        ],
        capture_output=True, check=True,
    )
    total_dur = _probe_duration(OUT_MP4)
    print(f"VIDEO_OK: {OUT_MP4} ({OUT_MP4.stat().st_size:,} bytes, {total_dur:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
