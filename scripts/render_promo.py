"""渲染湖工大校园网助手 GitHub 极客极简科技风宣传片（1080p MP4 + README GIF）。"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import imageio_ffmpeg  # noqa: E402
from promo.audio import generate_soundtrack  # noqa: E402
from promo.scenes_b import render_frame  # noqa: E402
from promo.theme import FPS, H, TOTAL_DURATION, TOTAL_FRAMES, W  # noqa: E402

KEYFRAME_TIMES = [
    ("01_pain_points", 2.4),
    ("02_hero_reveal", 6.2),
    ("03_setup_demo", 11.5),
    ("04_keepalive_tray", 15.6),
    ("05_bento_features", 19.3),
    ("06_outro_cta", 22.8),
]


def export_keyframes(out_dir: Path) -> list[Path]:
    kf_dir = out_dir / "keyframes"
    kf_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for name, ts in KEYFRAME_TIMES:
        p = kf_dir / f"{name}.png"
        render_frame(ts).save(p, format="PNG")
        saved.append(p)
        print(f"[Keyframe] {p.name} (t={ts:.1f}s)")
    return saved


def render_mp4_and_gif(out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    mp4_path = out_dir / "HBUT-Campus-Net-Promo.mp4"
    gif_path = out_dir / "HBUT-Campus-Net-Preview.gif"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        wav_path = tmp_dir / "soundtrack.wav"
        print(f"=== 1. 合成电子氛围配乐 ({TOTAL_DURATION:.1f}s, 44.1kHz Stereo) ===")
        generate_soundtrack(wav_path, total_duration=TOTAL_DURATION)

        print(f"=== 2. 渲染 1080p {FPS}fps 视频 ({TOTAL_FRAMES} 帧) ===")
        cmd = [
            ffmpeg,
            "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-s", f"{W}x{H}",
            "-pix_fmt", "rgb24",
            "-r", str(FPS),
            "-i", "-",
            "-i", str(wav_path),
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            str(mp4_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        t0 = time.monotonic()
        try:
            for idx in range(TOTAL_FRAMES):
                ts = idx / FPS
                frame = render_frame(ts)
                proc.stdin.write(frame.tobytes())
                if (idx + 1) % 90 == 0 or idx + 1 == TOTAL_FRAMES:
                    elapsed = time.monotonic() - t0
                    pct = (idx + 1) * 100.0 / TOTAL_FRAMES
                    print(f"  进度: {idx + 1}/{TOTAL_FRAMES} ({pct:5.1f}%) - 已用 {elapsed:.1f}s", flush=True)
        finally:
            proc.stdin.close()
        stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg MP4 编码失败 (rc={rc}):\n{stderr[-1200:]}")

        print("=== 3. 生成 GitHub README 轻量高清预览动图 (.gif) ===")
        palette = tmp_dir / "palette.png"
        vf_base = "fps=10,scale=640:-1:flags=lanczos"
        subprocess.run(
            [ffmpeg, "-y", "-i", str(mp4_path), "-vf", f"{vf_base},palettegen=max_colors=96:stats_mode=diff", str(palette)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i", str(mp4_path),
                "-i", str(palette),
                "-lavfi", f"{vf_base}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=2:diff_mode=rectangle",
                str(gif_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    mp4_mb = mp4_path.stat().st_size / (1024 * 1024)
    gif_mb = gif_path.stat().st_size / (1024 * 1024)
    print(f"\n[OK] MP4: {mp4_path} ({mp4_mb:.2f} MB)")
    print(f"[OK] GIF: {gif_path} ({gif_mb:.2f} MB)")
    return mp4_path, gif_path


def main() -> int:
    ap = argparse.ArgumentParser(description="渲染湖工大校园网助手宣传片")
    ap.add_argument("--out", default=str(ROOT / "promo"), help="输出目录")
    ap.add_argument("--keyframes-only", action="store_true", help="仅导出 6 张关键帧用于快速视觉质检")
    args = ap.parse_args()

    out_dir = Path(args.out)
    export_keyframes(out_dir)
    if not args.keyframes_only:
        render_mp4_and_gif(out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
