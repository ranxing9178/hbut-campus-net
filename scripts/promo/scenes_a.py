"""宣传片前 3 幕：痛点共鸣 -> 主角登场 -> 一键首次配置交互演示。"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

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


def scene_1_pain_points(t: float) -> Image.Image:
    """0.0s - 4.0s：三张校园网痛点告警卡片依次弹入，最后被极光光束横扫清屏。"""
    canvas = make_backdrop(t, accent=RED, accent2=AMBER)
    # 顶部小标签
    a_head = ease_out_cubic(seg(t, 0.08, 0.45))
    draw_text(canvas, (W / 2, 145), "EVERY DAY ON CAMPUS NETWORK", font(24, "mono"), color=RED, alpha=a_head * 0.9, anchor="mm")
    draw_text(canvas, (W / 2, 212), "还在被校园网折磨吗？", font(66, "bold"), color=TEXT_MAIN, alpha=a_head, anchor="mm")

    cards = [
        (0.45, RED, "ERROR 302", "每次开机 / 连 Wi-Fi，都要手动打开浏览器反复登录"),
        (1.05, AMBER, "DISCONNECTED", "寝室打游戏、挂下载、跑实验时突然掉线断网"),
        (1.65, RED, "PROXY CONFLICT", "开着 Clash / Steam++ 门户打不开，还总自动弹网页"),
    ]
    # 3.15s - 3.95s 极光蓝扫描光束清屏
    sweep = ease_in_out_cubic(seg(t, 3.10, 0.80))
    sweep_x = lerp(-240, W + 240, sweep)

    for idx, (t0, col, tag, desc) in enumerate(cards):
        p = ease_out_cubic(seg(t, t0, 0.50))
        if p <= 0.01:
            continue
        cy = 390 + idx * 170
        cx_base = W / 2
        slide_x = lerp(-120 if idx % 2 == 0 else 120, 0, p)
        # 扫屏经过后淡出左移
        fade_out = 1.0 - clamp01((sweep_x - (cx_base - 480)) / 360.0) if sweep > 0.01 else 1.0
        alpha = p * fade_out
        if alpha <= 0.01:
            continue

        x1, y1 = cx_base - 560 + slide_x, cy - 58
        x2, y2 = cx_base + 560 + slide_x, cy + 58
        draw_glass_card(
            canvas,
            (x1, y1, x2, y2),
            radius=20,
            fill=(24, 18, 28, 220),
            border=(*col, 140),
            border_width=2,
            alpha_scale=alpha,
        )
        # 左侧状态指示竖条 + 标签
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.rounded_rectangle((int(x1 + 18), int(y1 + 22), int(x1 + 26), int(y2 - 22)), radius=4, fill=(*col, int(240 * alpha)))
        d.rounded_rectangle((int(x1 + 48), int(cy - 20), int(x1 + 258), int(cy + 20)), radius=10, fill=(*col, int(42 * alpha)), outline=(*col, int(150 * alpha)), width=1)
        canvas.alpha_composite(ov)
        draw_text(canvas, (x1 + 153, cy), tag, font(20, "mono"), color=col, alpha=alpha, anchor="mm")
        draw_text(canvas, (x1 + 286, cy), desc, font(30, "reg"), color=TEXT_MAIN, alpha=alpha, anchor="lm")

    # 扫屏激光束
    if 0.01 < sweep < 0.99:
        paste_glow(canvas, sweep_x, H / 2, CYAN, 340, 150)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.line([(int(sweep_x), 0), (int(sweep_x), H)], fill=(*CYAN, 230), width=6)
        d.line([(int(sweep_x), 0), (int(sweep_x), H)], fill=(255, 255, 255, 220), width=2)
        canvas.alpha_composite(ov)

    return canvas


def scene_2_hero_reveal(lt: float, gt: float) -> Image.Image:
    """4.0s - 8.0s：主角湖工大校园网助手震撼登场。"""
    canvas = make_backdrop(gt, accent=CYAN, accent2=GREEN)
    fade_out = 1.0 - ease_in_out_cubic(seg(lt, 3.45, 0.55))

    # 居中极光大光晕
    p_icon = ease_out_back(seg(lt, 0.08, 0.72))
    paste_glow(canvas, W / 2, 340, CYAN, 360, int(135 * clamp01(p_icon) * fade_out))
    paste_glow(canvas, W / 2, 340, GREEN, 220, int(90 * clamp01(p_icon) * fade_out))

    # 品牌圆角图标缩放弹入
    icon_size = int(176 * max(0.05, p_icon))
    draw_brand_badge(canvas, W / 2, 340, icon_size, alpha=clamp01(p_icon) * fade_out)

    # 主标题 + 副标题
    p_title = ease_out_expo(seg(lt, 0.45, 0.75))
    ty = lerp(555, 515, p_title)
    draw_text(canvas, (W / 2, ty), "湖工大校园网助手", font(84, "bold"), color=TEXT_MAIN, alpha=p_title * fade_out, anchor="mm")

    p_sub = ease_out_cubic(seg(lt, 0.80, 0.65))
    draw_text(
        canvas,
        (W / 2, 608),
        "HBUT Campus Net   ·   v1.2.4   ·   Open Source",
        font(30, "mono"),
        color=CYAN,
        alpha=p_sub * fade_out,
        anchor="mm",
    )

    p_desc = ease_out_cubic(seg(lt, 1.15, 0.60))
    draw_text(
        canvas,
        (W / 2, 682),
        "面向湖北工业大学同学的开源校园网自动登录与断线保活助手",
        font(32, "reg"),
        color=TEXT_SUB,
        alpha=p_desc * fade_out,
        anchor="mm",
    )

    # 底部 3 枚极客胶囊徽章依次弹入
    pills = [
        (W / 2 - 420, "免装 Python · 双击即用", CYAN, 1.50),
        (W / 2, "有线 / iHBUT Wi-Fi 全支持", GREEN, 1.72),
        (W / 2 + 420, "Windows 10 / 11 · MIT 开源", INDIGO, 1.94),
    ]
    for px, label, col, start in pills:
        pp = ease_out_back(seg(lt, start, 0.55))
        py = lerp(835, 795, clamp01(pp))
        draw_pill(canvas, px, py, label, font(24, "bold"), accent=col, alpha=clamp01(pp) * fade_out)

    return canvas


def scene_3_setup_demo(lt: float, gt: float) -> Image.Image:
    """8.0s - 12.5s：零门槛首次配置界面交互演示（自动打字 + 点击测试登录 + 秒级通过）。"""
    canvas = make_backdrop(gt, accent=BLUE, accent2=CYAN)
    fade_in = ease_out_cubic(seg(lt, 0.0, 0.45))
    fade_out = 1.0 - ease_in_out_cubic(seg(lt, 3.95, 0.55))
    vis = fade_in * fade_out

    # 左侧文案区
    lx = 120
    draw_text(canvas, (lx, 240), "01 / ZERO-FRICTION SETUP", font(24, "mono"), color=CYAN, alpha=vis)
    draw_text(canvas, (lx, 300), "首次双击\n30 秒搞定", font(68, "bold"), color=TEXT_MAIN, alpha=vis)
    bullets = [
        ("自动识别运营商", "校园网 / 电信 DX / 联通 LT / 移动 YD", 0.45),
        ("Windows DPAPI 加密", "密码仅本机用户可解，绝不落明文", 0.80),
        ("开机静默常驻托盘", "无需管理员权限，无需折腾计划任务", 1.15),
    ]
    for idx, (head, sub, st) in enumerate(bullets):
        pb = ease_out_cubic(seg(lt, st, 0.45)) * vis
        by = 535 + idx * 125
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.ellipse((lx, by + 10, lx + 14, by + 24), fill=(*GREEN, int(240 * pb)))
        canvas.alpha_composite(ov)
        draw_text(canvas, (lx + 32, by), head, font(30, "bold"), color=TEXT_MAIN, alpha=pb)
        draw_text(canvas, (lx + 32, by + 44), sub, font(23, "reg"), color=TEXT_SUB, alpha=pb)

    # 右侧精致暗色设置窗口 Mockup
    win_p = ease_out_cubic(seg(lt, 0.12, 0.55))
    wx1, wy1 = 830, int(lerp(200, 145, win_p))
    wx2, wy2 = 1790, wy1 + 790
    paste_glow(canvas, (wx1 + wx2) / 2, (wy1 + wy2) / 2, CYAN, 440, int(65 * vis))
    draw_glass_card(canvas, (wx1, wy1, wx2, wy2), radius=24, fill=(15, 23, 42, 235), border=(56, 189, 248, 95), alpha_scale=vis)

    # 窗口标题栏
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.line([(wx1 + 2, wy1 + 66), (wx2 - 2, wy1 + 66)], fill=(148, 163, 184, int(45 * vis)), width=1)
    for k, c in enumerate(((239, 68, 68), (245, 158, 11), (34, 197, 94))):
        d.ellipse((wx1 + 28 + k * 24, wy1 + 25, wx1 + 42 + k * 24, wy1 + 39), fill=(*c, int(220 * vis)))
    canvas.alpha_composite(ov)
    draw_text(canvas, (wx1 + 120, wy1 + 32), "湖工大校园网助手 v1.2.4  -  首次配置", font(22, "bold"), color=TEXT_SUB, alpha=vis, anchor="lm")

    # 动态输入表单内容
    user_full = "2024102****"
    u_len = int(len(user_full) * clamp01(seg(lt, 0.55, 0.65)))
    pwd_len = int(10 * clamp01(seg(lt, 1.25, 0.55)))
    svc_shown = "自动探测（推荐 · DX / LT / YD）" if lt >= 1.85 else "请选择接入运营商..."
    wifi_shown = "iHBUT（可选 · 礼让手机热点）" if lt >= 2.15 else "不启用（有线网或系统管理）"

    fields = [
        ("学号 / 账号", user_full[:u_len] + ("|" if 0.55 <= lt < 1.25 and int(lt * 10) % 2 == 0 else ""), lt >= 0.55),
        ("校园网密码", "•" * pwd_len + ("|" if 1.25 <= lt < 1.85 and int(lt * 10) % 2 == 0 else ""), lt >= 1.25),
        ("接入运营商", svc_shown, lt >= 1.85),
        ("自动连 Wi-Fi", wifi_shown, lt >= 2.15),
    ]
    for i, (label, val, active) in enumerate(fields):
        fy = wy1 + 115 + i * 102
        draw_text(canvas, (wx1 + 48, fy + 28), label, font(24, "reg"), color=TEXT_SUB, alpha=vis, anchor="lm")
        draw_glass_card(
            canvas,
            (wx1 + 245, fy, wx2 - 48, fy + 60),
            radius=12,
            fill=(9, 14, 28, 225),
            border=(*CYAN, 150) if active else (148, 163, 184, 55),
            border_width=2,
            alpha_scale=vis,
        )
        draw_text(canvas, (wx1 + 268, fy + 30), val, font(24, "mono" if i < 2 else "reg"), color=TEXT_MAIN if active else TEXT_DIM, alpha=vis, anchor="lm")

    # 开机自启复选框
    chk_y = wy1 + 542
    checked = lt >= 2.35
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.rounded_rectangle(
        (wx1 + 48, chk_y, wx1 + 78, chk_y + 30),
        radius=7,
        fill=(*GREEN, int(230 * vis)) if checked else (15, 23, 42, int(200 * vis)),
        outline=(*GREEN, int(240 * vis)) if checked else (148, 163, 184, int(120 * vis)),
        width=2,
    )
    if checked:
        d.line([(wx1 + 55, chk_y + 15), (wx1 + 61, chk_y + 22), (wx1 + 72, chk_y + 8)], fill=(255, 255, 255, int(255 * vis)), width=3)
    canvas.alpha_composite(ov)
    draw_text(canvas, (wx1 + 96, chk_y + 15), "开机自动启动（后台静默驻留系统托盘，断网自动重连）", font(23, "reg"), color=TEXT_MAIN, alpha=vis, anchor="lm")

    # 按钮：测试登录并保存（2.65s 点击按下，3.20s 变绿色成功横幅）
    btn_box = (wx1 + 48, wy1 + 615, wx1 + 430, wy1 + 688)
    clicked = lt >= 2.65
    done = lt >= 3.20
    btn_col = GREEN if done else (CYAN if clicked else BLUE)
    draw_glass_card(
        canvas,
        btn_box,
        radius=14,
        fill=(*btn_col, 235),
        border=(255, 255, 255, 110),
        border_width=2,
        alpha_scale=vis,
    )
    btn_text = "登录成功并已加密保存" if done else ("正在检测并测试登录..." if clicked else "测试登录并保存")
    btn_cx = (btn_box[0] + btn_box[2]) / 2
    btn_cy = (btn_box[1] + btn_box[3]) / 2
    if done:
        # 按钮内矢量小对勾 + 文字居中对齐
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        gx, gy = btn_cx - 146, btn_cy
        d.line([(gx - 9, gy + 1), (gx - 2, gy + 8), (gx + 10, gy - 7)], fill=(7, 11, 20, int(255 * vis)), width=4)
        canvas.alpha_composite(ov)
        draw_text(canvas, (btn_cx + 14, btn_cy), btn_text, font(26, "bold"), color=(7, 11, 20), alpha=vis, anchor="mm")
    else:
        draw_text(canvas, (btn_cx, btn_cy), btn_text, font(26, "bold"), color=TEXT_MAIN, alpha=vis, anchor="mm")

    # 成功状态提示条
    if done:
        p_ok = ease_out_cubic(seg(lt, 3.20, 0.35)) * vis
        draw_text(
            canvas,
            (wx1 + 460, wy1 + 652),
            "连通性确认通过 · 耗时 1.6s",
            font(24, "bold"),
            color=GREEN,
            alpha=p_ok,
            anchor="lm",
        )
        paste_glow(canvas, (btn_box[0] + btn_box[2]) / 2, (btn_box[1] + btn_box[3]) / 2, GREEN, 220, int(110 * p_ok))

    # 丝滑虚拟光标移动到按钮
    cur_p = ease_in_out_cubic(seg(lt, 2.05, 0.58))
    if lt >= 2.05 and lt < 3.5:
        cx = lerp(wx2 - 90, (btn_box[0] + btn_box[2]) / 2 + 40, cur_p)
        cy = lerp(wy1 + 360, (btn_box[1] + btn_box[3]) / 2 + 10, cur_p)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        if 2.65 <= lt < 3.05:
            rp = (lt - 2.65) / 0.40
            rr = int(12 + 46 * rp)
            d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=(*CYAN, int(220 * (1 - rp) * vis)), width=3)
        poly = [(cx, cy), (cx, cy + 28), (cx + 8, cy + 21), (cx + 15, cy + 31), (cx + 20, cy + 28), (cx + 13, cy + 18), (cx + 22, cy + 18)]
        d.polygon(poly, fill=(255, 255, 255, int(245 * vis)), outline=(15, 23, 42, int(220 * vis)))
        canvas.alpha_composite(ov)

    return canvas
