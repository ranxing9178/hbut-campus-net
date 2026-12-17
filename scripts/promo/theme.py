"""宣传片视觉基座：配色体系、物理缓动、字体加载、暗黑极客背景与磨砂玻璃 UI 组件。"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1920, 1080
FPS = 30
TOTAL_DURATION = 24.5
TOTAL_FRAMES = int(round(TOTAL_DURATION * FPS))

# 极客暗黑配色体系（Linear / Raycast / Apple Keynote 风格）
BG_TOP = (7, 11, 20)
BG_BOT = (13, 21, 38)
CYAN = (56, 189, 248)
BLUE = (59, 130, 246)
GREEN = (34, 197, 94)
AMBER = (245, 158, 11)
RED = (239, 68, 68)
INDIGO = (99, 102, 241)
TEXT_MAIN = (248, 250, 252)
TEXT_SUB = (148, 163, 184)
TEXT_DIM = (100, 116, 139)

FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_MONO = r"C:\Windows\Fonts\consolab.ttf"
FONT_MONO_REG = r"C:\Windows\Fonts\consola.ttf"


# ---------------------------------------------------------------- 缓动曲线
def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def ease_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def ease_out_expo(t: float) -> float:
    t = clamp01(t)
    return 1.0 if t >= 1.0 else 1.0 - (2.0 ** (-10.0 * t))


def ease_out_back(t: float) -> float:
    t = clamp01(t)
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def seg(t: float, start: float, dur: float) -> float:
    return clamp01((t - start) / max(dur, 1e-6))


# ---------------------------------------------------------------- 字体缓存
@lru_cache(maxsize=64)
def font(size: int, style: str = "bold") -> ImageFont.FreeTypeFont:
    path = {
        "bold": FONT_BOLD,
        "reg": FONT_REG,
        "mono": FONT_MONO,
        "mono_reg": FONT_MONO_REG,
    }.get(style, FONT_BOLD)
    if Path(path).exists():
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


# ---------------------------------------------------------------- 静态底图与辉光预渲染
@lru_cache(maxsize=1)
def _base_gradient_and_grid() -> Image.Image:
    """预生成深空垂直渐变 + 极细科技点阵网格底图，加速逐帧渲染。"""
    y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    arr = np.zeros((H, W, 3), dtype=np.uint8)
    for c in range(3):
        arr[:, :, c] = np.clip(BG_TOP[c] * (1.0 - y) + BG_BOT[c] * y, 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB").convert("RGBA")

    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(grid)
    step = 64
    for gx in range(0, W, step):
        d.line([(gx, 0), (gx, H)], fill=(148, 163, 184, 11), width=1)
    for gy in range(0, H, step):
        d.line([(0, gy), (W, gy)], fill=(148, 163, 184, 11), width=1)
    for gx in range(0, W, step * 2):
        for gy in range(0, H, step * 2):
            d.ellipse((gx - 1, gy - 1, gx + 1, gy + 1), fill=(56, 189, 248, 32))
    return Image.alpha_composite(img, grid)


@lru_cache(maxsize=16)
def _glow_sprite(color: tuple[int, int, int], radius: int, alpha: int) -> Image.Image:
    """预渲染柔和径向光晕贴图，直接合成无逐帧高斯模糊开销。"""
    s = radius * 2
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    dist = np.sqrt((xx - radius) ** 2 + (yy - radius) ** 2) / max(radius, 1)
    falloff = np.clip(1.0 - dist, 0.0, 1.0) ** 2.4
    rgba = np.zeros((s, s, 4), dtype=np.uint8)
    rgba[:, :, 0] = color[0]
    rgba[:, :, 1] = color[1]
    rgba[:, :, 2] = color[2]
    rgba[:, :, 3] = np.clip(falloff * alpha, 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def paste_glow(canvas: Image.Image, cx: float, cy: float, color: tuple[int, int, int], radius: int, alpha: int) -> None:
    if alpha <= 0:
        return
    sp = _glow_sprite(color, radius, min(255, alpha))
    canvas.alpha_composite(sp, (int(cx - radius), int(cy - radius)))


# 固定随机粒子参数（确定性无闪烁）
_RNG = np.random.default_rng(2026)
_PARTICLES = [
    (
        float(_RNG.uniform(0, W)),
        float(_RNG.uniform(0, H)),
        float(_RNG.uniform(12, 34)),
        float(_RNG.uniform(1.5, 3.6)),
        float(_RNG.uniform(0, math.tau)),
        CYAN if i % 3 else GREEN,
    )
    for i in range(36)
]


def make_backdrop(t: float, accent: tuple[int, int, int] = CYAN, accent2: tuple[int, int, int] = INDIGO) -> Image.Image:
    """生成第 t 秒的动态极客暗黑背景。"""
    canvas = _base_gradient_and_grid().copy()
    # 两团缓慢呼吸漂移的极光辉光
    gx1 = W * 0.28 + math.sin(t * 0.45) * 140
    gy1 = H * 0.24 + math.cos(t * 0.35) * 70
    gx2 = W * 0.74 + math.cos(t * 0.4) * 150
    gy2 = H * 0.78 + math.sin(t * 0.3) * 80
    paste_glow(canvas, gx1, gy1, accent, 520, 68)
    paste_glow(canvas, gx2, gy2, accent2, 540, 56)

    # 缓慢上升的微光粒子
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for px0, py0, speed, rad, phase, col in _PARTICLES:
        px = (px0 + math.sin(t * 0.7 + phase) * 26) % W
        py = (py0 - t * speed) % H
        a = int(38 + 34 * (0.5 + 0.5 * math.sin(t * 2.1 + phase)))
        d.ellipse((px - rad, py - rad, px + rad, py + rad), fill=(*col, a))
    # 顶部极细 HUD 状态装饰线
    d.line([(64, 44), (220, 44)], fill=(*CYAN, 90), width=2)
    d.line([(W - 220, H - 44), (W - 64, H - 44)], fill=(*CYAN, 70), width=2)
    return Image.alpha_composite(canvas, overlay)


# ---------------------------------------------------------------- UI 原语
def draw_glass_card(
    canvas: Image.Image,
    box: tuple[float, float, float, float],
    radius: int = 22,
    fill: tuple[int, int, int, int] = (17, 25, 42, 215),
    border: tuple[int, int, int, int] = (148, 163, 184, 58),
    border_width: int = 2,
    alpha_scale: float = 1.0,
) -> None:
    if alpha_scale <= 0.01:
        return
    x1, y1, x2, y2 = map(int, box)
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    f = (fill[0], fill[1], fill[2], int(fill[3] * clamp01(alpha_scale)))
    b = (border[0], border[1], border[2], int(border[3] * clamp01(alpha_scale)))
    d.rounded_rectangle((x1, y1, x2, y2), radius=radius, fill=f, outline=b, width=border_width)
    # 顶部 1px 玻璃高光边
    hi_a = int(42 * clamp01(alpha_scale))
    d.line([(x1 + radius, y1 + 1), (x2 - radius, y1 + 1)], fill=(255, 255, 255, hi_a), width=1)
    canvas.alpha_composite(ov)


def draw_text(
    canvas: Image.Image,
    pos: tuple[float, float],
    text: str,
    fnt: ImageFont.FreeTypeFont,
    color: tuple[int, int, int] = TEXT_MAIN,
    alpha: float = 1.0,
    anchor: str = "la",
) -> None:
    if alpha <= 0.01 or not text:
        return
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.text((int(pos[0]), int(pos[1])), text, font=fnt, fill=(*color, int(255 * clamp01(alpha))), anchor=anchor)
    canvas.alpha_composite(ov)


def draw_pill(
    canvas: Image.Image,
    cx: float,
    cy: float,
    text: str,
    fnt: ImageFont.FreeTypeFont,
    accent: tuple[int, int, int] = CYAN,
    alpha: float = 1.0,
    pad_x: int = 26,
    pad_y: int = 12,
) -> tuple[int, int]:
    if alpha <= 0.01:
        return 0, 0
    tmp = ImageDraw.Draw(canvas)
    bbox = tmp.textbbox((0, 0), text, font=fnt)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    bw, bh = tw + pad_x * 2, th + pad_y * 2
    box = (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)
    draw_glass_card(
        canvas,
        box,
        radius=bh // 2,
        fill=(accent[0] // 7 + 12, accent[1] // 7 + 18, accent[2] // 7 + 28, 200),
        border=(*accent, 145),
        border_width=2,
        alpha_scale=alpha,
    )
    draw_text(canvas, (cx, cy), text, fnt, color=TEXT_MAIN, alpha=alpha, anchor="mm")
    return bw, bh


def draw_brand_badge(canvas: Image.Image, cx: float, cy: float, size: int, alpha: float = 1.0) -> None:
    """绘制与项目一致的高光圆角盾牌 + Wi-Fi 信号图标。"""
    if alpha <= 0.01 or size < 10:
        return
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    half = size // 2
    x1, y1, x2, y2 = int(cx - half), int(cy - half), int(cx + half), int(cy + half)
    a = clamp01(alpha)
    # 主圆角方块
    d.rounded_rectangle(
        (x1, y1, x2, y2),
        radius=int(size * 0.24),
        fill=(14, 116, 144, int(235 * a)),
        outline=(56, 189, 248, int(220 * a)),
        width=max(2, size // 36),
    )
    # 内部 Wi-Fi 三道弧 + 圆点
    w_col = (255, 255, 255, int(245 * a))
    g_col = (74, 222, 128, int(255 * a))
    dot_y = cy + size * 0.20
    lw = max(3, size // 16)
    for k, scale in enumerate((0.22, 0.38, 0.54)):
        r = size * scale
        arc_box = (cx - r, dot_y - r, cx + r, dot_y + r)
        d.arc(arc_box, start=225, end=315, fill=w_col if k < 2 else g_col, width=lw)
    dr = max(4, size * 0.065)
    d.ellipse((cx - dr, dot_y - dr, cx + dr, dot_y + dr), fill=g_col)
    canvas.alpha_composite(ov)
