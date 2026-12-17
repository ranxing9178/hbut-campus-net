"""宣传片后 3 幕：秒级重连与托盘常驻 -> 六大特性 Bento Grid -> 开源号召 CTA 与总帧调度。"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .scenes_a import scene_1_pain_points, scene_2_hero_reveal, scene_3_setup_demo
from .theme import (
    AMBER,
    BLUE,
    CYAN,
    GREEN,
    H,
    INDIGO,
    RED,
    TEXT_DIM,
    TEXT_MAIN,
    TEXT_SUB,
    W,
    clamp01,
    draw_brand_badge,
    draw_glass_card,
    draw_pill,
    draw_text,
    ease_in_out_cubic,
    ease_out_back,
    ease_out_cubic,
    ease_out_expo,
    font,
    lerp,
    make_backdrop,
    paste_glow,
    seg,
)


def scene_4_keepalive_and_tray(lt: float, gt: float) -> Image.Image:
    """12.5s - 17.0s：左侧实时链路拓扑（绕过代理 -> 锐捷 RSA 认证 -> 外网直通），右侧托盘菜单变绿演示。"""
    # 三阶段状态：0~1.1s 断网红灯 -> 1.1~2.35s 检测/认证黄灯 -> 2.35s+ 在线绿灯
    if lt < 1.10:
        st_col, st_txt, st_sub = RED, "断网中 · 检测到插网/唤醒", "NotifyAddrChange 事件立即触发"
    elif lt < 2.35:
        st_col, st_txt, st_sub = AMBER, "未认证 · 正在自动登录...", "绕过 Clash 代理 → RSA 加密提交"
    else:
        st_col, st_txt, st_sub = GREEN, "在线（校园网已连通）", "2.1 秒自动恢复联网 · 静默保活"

    canvas = make_backdrop(gt, accent=st_col, accent2=CYAN)
    vis = ease_out_cubic(seg(lt, 0.0, 0.45)) * (1.0 - ease_in_out_cubic(seg(lt, 3.95, 0.55)))

    # 顶部标题
    draw_text(canvas, (120, 108), "02 / SMART KEEP-ALIVE & SYSTEM TRAY", font(24, "mono"), color=CYAN, alpha=vis)
    draw_text(canvas, (120, 160), "插网唤醒 2 秒重连，静默常驻系统托盘", font(54, "bold"), color=TEXT_MAIN, alpha=vis)

    # 左侧：动态网络链路拓扑卡片
    lx1, ly1, lx2, ly2 = 120, 275, 1140, 920
    draw_glass_card(canvas, (lx1, ly1, lx2, ly2), radius=24, fill=(14, 21, 37, 225), border=(*st_col, 95), alpha_scale=vis)
    draw_text(canvas, (lx1 + 42, ly1 + 42), "LIVE AUTH PIPELINE", font(22, "mono"), color=TEXT_DIM, alpha=vis)

    # 三个拓扑节点
    nodes = [
        (lx1 + 175, ly1 + 255, "本机网卡", "有线 / iHBUT", CYAN),
        (lx1 + 510, ly1 + 255, "172.16.54.18", "锐捷 ePortal", AMBER if lt < 2.35 else CYAN),
        (lx1 + 845, ly1 + 255, "外网直通", "204 探针在线", GREEN if lt >= 2.35 else TEXT_DIM),
    ]
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    # 节点间连线与流动数据包光点
    for i in range(2):
        ax, ay = nodes[i][0] + 105, nodes[i][1]
        bx, by = nodes[i + 1][0] - 105, nodes[i + 1][1]
        active_line = (i == 0 and lt >= 1.10) or (i == 1 and lt >= 2.35)
        lcol = GREEN if (lt >= 2.35) else (AMBER if active_line else TEXT_DIM)
        d.line([(ax, ay), (bx, by)], fill=(*lcol, int((200 if active_line else 70) * vis)), width=4)
        if active_line:
            for k in range(3):
                prog = ((gt * 1.3 + k * 0.33) % 1.0)
                px = lerp(ax, bx, prog)
                d.ellipse((px - 7, ay - 7, px + 7, ay + 7), fill=(*lcol, int(250 * vis)))
    canvas.alpha_composite(ov)

    # 连线上方极客标签
    draw_pill(canvas, (nodes[0][0] + nodes[1][0]) / 2, ly1 + 175, "强制绕过代理", font(19, "bold"), accent=CYAN, alpha=vis, pad_x=16, pad_y=8)
    draw_pill(canvas, (nodes[1][0] + nodes[2][0]) / 2, ly1 + 175, "RSAUtils 加密", font(19, "bold"), accent=GREEN if lt >= 2.35 else INDIGO, alpha=vis, pad_x=16, pad_y=8)

    for nx, ny, title, sub, col in nodes:
        draw_glass_card(canvas, (nx - 105, ny - 62, nx + 105, ny + 62), radius=18, fill=(10, 16, 30, 235), border=(*col, 165), alpha_scale=vis)
        draw_text(canvas, (nx, ny - 16), title, font(25, "bold"), color=TEXT_MAIN, alpha=vis, anchor="mm")
        draw_text(canvas, (nx, ny + 22), sub, font(19, "reg"), color=col, alpha=vis, anchor="mm")

    # 底部实时事件日志条
    log_box = (lx1 + 42, ly1 + 410, lx2 - 42, ly2 - 42)
    draw_glass_card(canvas, log_box, radius=16, fill=(8, 12, 22, 235), border=(148, 163, 184, 50), alpha_scale=vis)
    log_lines = [
        (0.25, TEXT_SUB, "[EVENT]  NotifyAddrChange: 检测到网卡/IP 变化，立即触发探活"),
        (1.15, AMBER, "[PORTAL] 302 重定向 -> 172.16.54.18/eportal/index.jsp"),
        (1.70, CYAN, "[AUTH]   密码已 RSA 加密 (256 hex)，service='DX' 提交成功"),
        (2.35, GREEN, "[ONLINE] 连通性探针 204 通过 — 托盘切换绿灯保活模式"),
    ]
    for idx, (ts, col, line) in enumerate(log_lines):
        if lt >= ts:
            pl = ease_out_cubic(seg(lt, ts, 0.30)) * vis
            draw_text(canvas, (log_box[0] + 24, log_box[1] + 26 + idx * 38), line, font(20, "reg"), color=col, alpha=pl)

    # 右侧：Windows 系统托盘菜单 Mockup + 状态指示灯
    rx1, ry1, rx2, ry2 = 1200, 275, 1800, 920
    draw_glass_card(canvas, (rx1, ry1, rx2, ry2), radius=24, fill=(15, 23, 42, 235), border=(*st_col, 130), alpha_scale=vis)

    # 顶部大托盘状态圆灯
    dot_cx, dot_cy = rx1 + 78, ry1 + 72
    paste_glow(canvas, dot_cx, dot_cy, st_col, 85, int(145 * vis))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.ellipse((dot_cx - 28, dot_cy - 28, dot_cx + 28, dot_cy + 28), fill=(255, 255, 255, int(240 * vis)))
    d.ellipse((dot_cx - 22, dot_cy - 22, dot_cx + 22, dot_cy + 22), fill=(*st_col, int(255 * vis)))
    d.line([(rx1 + 32, ry1 + 132), (rx2 - 32, ry1 + 132)], fill=(148, 163, 184, int(45 * vis)), width=1)
    canvas.alpha_composite(ov)
    draw_text(canvas, (rx1 + 128, ry1 + 55), st_txt, font(26, "bold"), color=TEXT_MAIN, alpha=vis, anchor="lm")
    draw_text(canvas, (rx1 + 128, ry1 + 92), st_sub, font(19, "reg"), color=st_col, alpha=vis, anchor="lm")

    menu_items = [
        ("立即检测 / 登录", False),
        ("打开校园网门户", False),
        ("注销当前登录", False),
        ("修改配置...", False),
        ("开机自启", True),
        ("导出脱敏诊断信息...", False),
        ("彻底卸载本程序...", False),
    ]
    hl_idx = int((lt * 1.9) % len(menu_items))
    for i, (label, is_checked) in enumerate(menu_items):
        my = ry1 + 162 + i * 65
        if i == hl_idx:
            draw_glass_card(
                canvas,
                (rx1 + 26, my - 8, rx2 - 26, my + 44),
                radius=12,
                fill=(*CYAN, 42),
                border=(*CYAN, 110),
                border_width=1,
                alpha_scale=vis,
            )
        col = GREEN if is_checked else (TEXT_MAIN if i == hl_idx else TEXT_SUB)
        if is_checked:
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            cx_k, cy_k = rx1 + 58, my + 18
            d.line([(cx_k - 7, cy_k), (cx_k - 1, cy_k + 6), (cx_k + 9, cy_k - 6)], fill=(*GREEN, int(255 * vis)), width=3)
            canvas.alpha_composite(ov)
            draw_text(canvas, (rx1 + 82, my + 18), label, font(24, "bold"), color=col, alpha=vis, anchor="lm")
        else:
            draw_text(canvas, (rx1 + 52, my + 18), label, font(24, "bold" if i == hl_idx else "reg"), color=col, alpha=vis, anchor="lm")

    return canvas


def scene_5_bento_features(lt: float, gt: float) -> Image.Image:
    """17.0s - 21.0s：苹果发布会式 2x3 Bento Grid 展示六大硬核特性。"""
    canvas = make_backdrop(gt, accent=INDIGO, accent2=CYAN)
    vis = ease_out_cubic(seg(lt, 0.0, 0.40)) * (1.0 - ease_in_out_cubic(seg(lt, 3.45, 0.55)))

    draw_text(canvas, (W / 2, 112), "03 / ENGINEERED FOR HBUT", font(24, "mono"), color=CYAN, alpha=vis, anchor="mm")
    draw_text(canvas, (W / 2, 174), "为湖工大打磨的六大硬核细节", font(58, "bold"), color=TEXT_MAIN, alpha=vis, anchor="mm")

    cards = [
        ("DPAPI 本地加密", "SECURITY", "账号密码仅本机当前 Windows\n用户可解开，绝不落明文", CYAN),
        ("插网 / 唤醒秒连", "INSTANT", "原生监听 NotifyAddrChange\n插网线、合盖唤醒 2 秒恢复", GREEN),
        ("礼让连校园 Wi-Fi", "SMART WI-FI", "可选自动连接 iHBUT\n绝不抢占你的手机热点与有线", BLUE),
        ("强制绕过代理", "NO CONFLICT", "原生 ProxyHandler 绕过\n完美兼容 Clash / Steam++", INDIGO),
        ("防锁号 + 防弹窗", "SAFE GUARD", "错密/验证码立即停手防锁号\n高级设置一键关自动弹网页", AMBER),
        ("单文件 + 一键卸载", "CLEAN", "仅 18 MB 零依赖单文件\n右键一键彻底清理，零残留", GREEN),
    ]

    cw, ch = 530, 310
    gap_x, gap_y = 42, 38
    start_x = (W - (cw * 3 + gap_x * 2)) / 2
    start_y = 265

    for idx, (title, tag, desc, col) in enumerate(cards):
        r, c = divmod(idx, 3)
        p = ease_out_back(seg(lt, 0.15 + idx * 0.16, 0.55))
        a = clamp01(p) * vis
        if a <= 0.01:
            continue
        x1 = start_x + c * (cw + gap_x)
        y1 = start_y + r * (ch + gap_y) + lerp(48, 0, clamp01(p))
        x2, y2 = x1 + cw, y1 + ch

        paste_glow(canvas, x1 + 90, y1 + 70, col, 140, int(48 * a))
        draw_glass_card(canvas, (x1, y1, x2, y2), radius=24, fill=(15, 23, 42, 226), border=(*col, 115), alpha_scale=a)

        # 顶部发光 tag
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.rounded_rectangle((int(x1 + 32), int(y1 + 30), int(x1 + 215), int(y1 + 66)), radius=10, fill=(*col, int(36 * a)), outline=(*col, int(140 * a)), width=1)
        canvas.alpha_composite(ov)
        draw_text(canvas, (x1 + 123, y1 + 48), tag, font(18, "mono"), color=col, alpha=a, anchor="mm")
        draw_text(canvas, (x1 + 32, y1 + 114), title, font(34, "bold"), color=TEXT_MAIN, alpha=a)
        for li, line in enumerate(desc.splitlines()):
            draw_text(canvas, (x1 + 32, y1 + 178 + li * 42), line, font(24, "reg"), color=TEXT_SUB, alpha=a)

    return canvas


def scene_6_outro_cta(lt: float, gt: float) -> Image.Image:
    """21.0s - 24.5s：开源号召与下载 CTA 收尾。"""
    canvas = make_backdrop(gt, accent=CYAN, accent2=GREEN)
    p_in = ease_out_cubic(seg(lt, 0.0, 0.55))
    p_out = 1.0 - ease_in_out_cubic(seg(lt, 2.95, 0.55))
    vis = p_in * p_out

    paste_glow(canvas, W / 2, 310, CYAN, 420, int(120 * vis))
    paste_glow(canvas, W / 2, 680, GREEN, 360, int(85 * vis))

    draw_brand_badge(canvas, W / 2, 265, 132, alpha=vis)
    draw_text(canvas, (W / 2, 415), "把校园网交给它，专注更重要的事", font(66, "bold"), color=TEXT_MAIN, alpha=vis, anchor="mm")
    draw_text(canvas, (W / 2, 498), "HBUT Campus Net   ·   Open Source on GitHub", font(30, "mono"), color=CYAN, alpha=vis, anchor="mm")

    # 两个 CTA 按钮卡片（带轻微呼吸高亮）
    pulse = 0.5 + 0.5 * math.sin(gt * 4.5)
    p_btn = ease_out_back(seg(lt, 0.35, 0.55))
    by = lerp(675, 635, clamp01(p_btn))
    ba = clamp01(p_btn) * vis

    # 主按钮：Download EXE（左侧手绘矢量下载图标 + 文字）
    draw_glass_card(
        canvas,
        (W / 2 - 495, by - 42, W / 2 + 65, by + 42),
        radius=42,
        fill=(14, 165, 233, int(220 + 25 * pulse)),
        border=(255, 255, 255, 160),
        border_width=2,
        alpha_scale=ba,
    )
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    ix, iy = int(W / 2 - 450), int(by)
    ic = (7, 11, 20, int(255 * ba))
    d.line([(ix, iy - 12), (ix, iy + 5)], fill=ic, width=3)
    d.line([(ix - 7, iy - 1), (ix, iy + 6), (ix + 7, iy - 1)], fill=ic, width=3)
    d.line([(ix - 10, iy + 11), (ix + 10, iy + 11)], fill=ic, width=3)
    canvas.alpha_composite(ov)
    draw_text(canvas, (W / 2 - 195, by), "Download  HBUT-Campus-Net.exe", font(26, "bold"), color=(7, 11, 20), alpha=ba, anchor="mm")

    # 副按钮：Star on GitHub
    draw_glass_card(
        canvas,
        (W / 2 + 95, by - 42, W / 2 + 470, by + 42),
        radius=42,
        fill=(17, 25, 42, 230),
        border=(*GREEN, int(160 + 70 * pulse)),
        border_width=2,
        alpha_scale=ba,
    )
    draw_text(canvas, (W / 2 + 282, by), "★   Star on GitHub", font(26, "bold"), color=TEXT_MAIN, alpha=ba, anchor="mm")

    # 底部极简开源声明
    draw_text(
        canvas,
        (W / 2, 845),
        "Made for HBUT Students   ·   MIT License   ·   Zero Telemetry   ·   Windows 10 / 11",
        font(22, "mono_reg"),
        color=TEXT_DIM,
        alpha=vis,
        anchor="mm",
    )

    return canvas


def render_frame(t: float) -> Image.Image:
    """按时间戳路由至对应幕并返回 RGB 图像。"""
    if t < 4.0:
        img = scene_1_pain_points(t)
    elif t < 8.0:
        img = scene_2_hero_reveal(t - 4.0, t)
    elif t < 12.5:
        img = scene_3_setup_demo(t - 8.0, t)
    elif t < 17.0:
        img = scene_4_keepalive_and_tray(t - 12.5, t)
    elif t < 21.0:
        img = scene_5_bento_features(t - 17.0, t)
    else:
        img = scene_6_outro_cta(t - 21.0, t)
    return img.convert("RGB")
