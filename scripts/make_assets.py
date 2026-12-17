"""生成应用多分辨率图标 assets/app.ico（供 PyInstaller 打包与窗口标题栏使用）。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def generate_icon(out_path: Path) -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 圆角蓝色盾牌/卡片背景
    draw.rounded_rectangle((12, 12, size - 12, size - 12), radius=54, fill="#1d4ed8")
    # 顶部渐变感高光层
    draw.rounded_rectangle((20, 20, size - 20, size - 20), radius=46, outline="#60a5fa", width=6)

    # 绘制三层 Wi-Fi 信号弧（白色）
    cx, cy = size // 2, int(size * 0.68)
    for r, w in ((92, 16), (60, 16)):
        bbox = (cx - r, cy - r, cx + r, cy + r)
        draw.arc(bbox, start=220, end=320, fill="#ffffff", width=w)

    # 中心在线绿点（呼应托盘在线状态）
    dot_r = 22
    draw.ellipse((cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r), fill="#4ade80", outline="#ffffff", width=4)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        out_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated icon: {out_path}")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    generate_icon(root / "assets" / "app.ico")
