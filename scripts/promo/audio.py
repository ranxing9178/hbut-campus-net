"""纯 numpy 合成极客极简科技风氛围配乐 + 踩点 UI 交互音效（44.1kHz 立体声 WAV）。"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100


def _midi_to_hz(note: float) -> float:
    return 440.0 * (2.0 ** ((note - 69.0) / 12.0))


def _add_pad_chord(
    left: np.ndarray,
    right: np.ndarray,
    start_s: float,
    dur_s: float,
    notes: list[int],
    amp: float = 0.085,
) -> None:
    """合成带微弱立体声失谐与柔和包络的温暖电子 Pad 和弦。"""
    i0 = int(start_s * SR)
    n = int(dur_s * SR)
    i1 = min(len(left), i0 + n)
    n = i1 - i0
    if n <= 0:
        return
    t = np.arange(n, dtype=np.float64) / SR
    # 柔和淡入淡出包络
    att = min(0.85, dur_s * 0.25)
    rel = min(1.0, dur_s * 0.30)
    env = np.ones(n, dtype=np.float64)
    na = max(1, int(att * SR))
    nr = max(1, int(rel * SR))
    env[:na] = np.sin(np.linspace(0, np.pi / 2, na)) ** 2
    env[-nr:] = np.cos(np.linspace(0, np.pi / 2, nr)) ** 2

    sig_l = np.zeros(n, dtype=np.float64)
    sig_r = np.zeros(n, dtype=np.float64)
    for idx, m in enumerate(notes):
        f = _midi_to_hz(m)
        # 基频 + 2/3 谐波（低通柔和感）+ 左右微失谐营造宽广空间感
        detune = 1.0022 if idx % 2 == 0 else 0.9978
        l_wave = (
            np.sin(2 * np.pi * f * t)
            + 0.28 * np.sin(2 * np.pi * f * 2 * t)
            + 0.09 * np.sin(2 * np.pi * f * 3 * t)
        )
        r_wave = (
            np.sin(2 * np.pi * (f * detune) * t + 0.4)
            + 0.28 * np.sin(2 * np.pi * (f * detune) * 2 * t + 0.2)
            + 0.09 * np.sin(2 * np.pi * (f * detune) * 3 * t)
        )
        sig_l += l_wave
        sig_r += r_wave

    scale = amp / max(len(notes), 1)
    left[i0:i1] += sig_l * env * scale
    right[i0:i1] += sig_r * env * scale


def _add_pluck(
    left: np.ndarray,
    right: np.ndarray,
    start_s: float,
    midi: float,
    dur_s: float = 0.45,
    amp: float = 0.09,
    pan: float = 0.0,
) -> None:
    """合成清脆极简的科技感 Pluck / 琶音音符。"""
    i0 = int(start_s * SR)
    n = int(dur_s * SR)
    i1 = min(len(left), i0 + n)
    n = i1 - i0
    if n <= 0:
        return
    t = np.arange(n, dtype=np.float64) / SR
    f = _midi_to_hz(midi)
    env = np.exp(-t * 7.5) * np.minimum(1.0, t / 0.008)
    wave_sig = (
        np.sin(2 * np.pi * f * t)
        + 0.35 * np.sin(2 * np.pi * f * 2 * t) * np.exp(-t * 10.0)
        + 0.12 * np.sin(2 * np.pi * f * 3 * t) * np.exp(-t * 14.0)
    ) * env * amp
    g_l = np.sqrt(0.5 * (1.0 - pan))
    g_r = np.sqrt(0.5 * (1.0 + pan))
    left[i0:i1] += wave_sig * g_l
    right[i0:i1] += wave_sig * g_r


def _add_sub_pulse(left: np.ndarray, right: np.ndarray, start_s: float, midi: float = 33, amp: float = 0.14) -> None:
    """柔和深沉的科技感低频底鼓脉冲。"""
    dur_s = 0.22
    i0 = int(start_s * SR)
    n = int(dur_s * SR)
    i1 = min(len(left), i0 + n)
    n = i1 - i0
    if n <= 0:
        return
    t = np.arange(n, dtype=np.float64) / SR
    f0 = _midi_to_hz(midi)
    freq_env = f0 * (1.0 + 1.4 * np.exp(-t * 36.0))
    phase = 2 * np.pi * np.cumsum(freq_env) / SR
    sig = np.sin(phase) * np.exp(-t * 13.0) * np.minimum(1.0, t / 0.004) * amp
    left[i0:i1] += sig
    right[i0:i1] += sig


def _add_whoosh(left: np.ndarray, right: np.ndarray, start_s: float, dur_s: float = 0.55, amp: float = 0.06) -> None:
    """转场丝滑扫频气流音效。"""
    i0 = int(start_s * SR)
    n = int(dur_s * SR)
    i1 = min(len(left), i0 + n)
    n = i1 - i0
    if n <= 0:
        return
    rng = np.random.default_rng(int(start_s * 1000) + 7)
    noise = rng.standard_normal(n)
    # 用滑动均值模拟柔和低通噪声
    kernel = np.ones(18) / 18.0
    smooth = np.convolve(noise, kernel, mode="same")
    t = np.linspace(0.0, 1.0, n)
    env = np.sin(np.pi * t) ** 2
    sweep = np.sin(2 * np.pi * np.cumsum(260 + 620 * t) / SR) * 0.35
    sig = (smooth * 0.75 + sweep) * env * amp
    left[i0:i1] += sig * (1.0 - 0.15 * t)
    right[i0:i1] += sig * (0.85 + 0.15 * t)


def generate_soundtrack(wav_path: Path, total_duration: float = 24.5) -> Path:
    """生成全片 24.5 秒立体声配乐并写入 WAV 文件。"""
    total_samples = int(round(total_duration * SR))
    left = np.zeros(total_samples, dtype=np.float64)
    right = np.zeros(total_samples, dtype=np.float64)

    # 1) 温暖科技感四和弦进行（Am9 -> Fmaj7 -> Cmaj7 -> G6 -> Am9 -> Cmaj9）
    chords = [
        (0.0, 4.2, [45, 52, 57, 60, 64, 67]),   # Scene 1: Am7
        (4.0, 4.3, [41, 48, 53, 57, 60, 64]),   # Scene 2: Fmaj7
        (8.0, 4.8, [48, 55, 60, 64, 67, 71]),   # Scene 3: Cmaj7
        (12.5, 4.8, [43, 50, 55, 59, 64, 67]),  # Scene 4: G6
        (17.0, 4.3, [45, 52, 57, 60, 64, 71]),  # Scene 5: Am9
        (21.0, 3.5, [48, 55, 60, 64, 67, 74]),  # Scene 6: Cmaj9 收尾
    ]
    for s, d, notes in chords:
        _add_pad_chord(left, right, s, d, notes, amp=0.14)

    # 2) 从第 4 秒主角登场开始加入稳健 120 BPM 柔和科技脉冲与极简琶音
    beat = 0.5  # 120 BPM
    arp_patterns = [
        [69, 72, 76, 79],  # F/Am
        [72, 76, 79, 83],  # Cmaj7
        [71, 74, 79, 83],  # G6
        [69, 72, 76, 83],  # Am9
    ]
    t_cur = 4.0
    step_idx = 0
    while t_cur < 21.2:
        if step_idx % 2 == 0:
            _add_sub_pulse(left, right, t_cur, midi=33 if step_idx % 8 < 4 else 36, amp=0.12)
        pat = arp_patterns[(step_idx // 8) % len(arp_patterns)]
        note = pat[step_idx % len(pat)]
        pan = -0.35 if step_idx % 2 == 0 else 0.35
        _add_pluck(left, right, t_cur, note, dur_s=0.38, amp=0.048, pan=pan)
        t_cur += beat * 0.5
        step_idx += 1

    # 3) 精准踩点交互音效
    for tr in (3.4, 7.8, 12.3, 16.8, 20.8):
        _add_whoosh(left, right, tr, dur_s=0.52, amp=0.065)

    # Scene 3 点击“测试登录并保存” + 登录成功清脆双音 Chime
    _add_pluck(left, right, 10.65, 76, dur_s=0.18, amp=0.09, pan=0.0)
    _add_pluck(left, right, 11.20, 79, dur_s=0.55, amp=0.10, pan=-0.15)
    _add_pluck(left, right, 11.34, 84, dur_s=0.75, amp=0.11, pan=0.15)

    # Scene 4 托盘绿灯在线提示双音
    _add_pluck(left, right, 14.85, 76, dur_s=0.45, amp=0.08, pan=-0.1)
    _add_pluck(left, right, 14.98, 83, dur_s=0.60, amp=0.09, pan=0.1)

    # Scene 6 结尾温暖上行和弦收尾
    for k, m in enumerate((72, 76, 79, 84)):
        _add_pluck(left, right, 21.35 + k * 0.12, m, dur_s=1.4, amp=0.075, pan=(k - 1.5) * 0.2)

    # 整体末尾平滑淡出 + 软限幅防削波
    fade_n = int(1.1 * SR)
    fade = np.cos(np.linspace(0, np.pi / 2, fade_n)) ** 2
    left[-fade_n:] *= fade
    right[-fade_n:] *= fade

    stereo = np.stack([left, right], axis=1)
    peak = float(np.max(np.abs(stereo))) or 1.0
    stereo = np.tanh((stereo / peak) * 1.15) * 0.88
    pcm = (stereo * 32767.0).astype(np.int16)

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return wav_path
