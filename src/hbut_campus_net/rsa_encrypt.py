#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""锐捷 ePortal 的 RSA 加密复刻（RSAUtils / Barrett，非标准 PKCS#1）。

算法来源：网关下发的 security.js（RSAUtils）+ AuthInterFace.js 的 encryptedPassword()

真实流程：
    plain = 密码 + ">" + mac          # mac 缺失时兜底 "111111111"
    rev   = plain[::-1]
    hex   = RSAUtils.encryptedString(key, rev)

encryptedString 的行为：
    - 把字符串按 charCode 打成 16-bit 小端 digit（每 2 个字符 -> 1 个 digit）
    - 用 0 补齐到 chunkSize 的整数倍
    - 每块做 pow(block, e, m)
    - 结果按 biToHex 规则输出：从最高 digit 往下，每个 digit 固定 4 位 hex
    - 多块之间用空格连接

chunkSize = 2 * biHighIndex(modulus)，modulus 为满长度时 = 2 * (hex长度/4 - 1)
"""
from __future__ import annotations


def _bi_high_index_from_hex(modulus_hex: str) -> int:
    """复刻 biFromHex + biHighIndex：返回最高非零 16-bit digit 的下标。"""
    n_digits = (len(modulus_hex) + 3) // 4
    m = int(modulus_hex, 16)
    for idx in range(n_digits - 1, -1, -1):
        if (m >> (16 * idx)) & 0xFFFF:
            return idx
    return 0


def _bi_to_hex(value: int) -> str:
    """复刻 RSAUtils.biToHex：从高 digit 到低 digit，每个 digit 固定 4 位 hex。"""
    if value == 0:
        return "0000"
    n_digits = (value.bit_length() + 15) // 16
    return "".join(
        f"{(value >> (16 * i)) & 0xFFFF:04x}" for i in range(n_digits - 1, -1, -1)
    )


def _char_codes(text: str) -> list[int]:
    """复刻 s.charCodeAt(i)：UTF-16 code unit。BMP 内与 ord() 相同。"""
    out: list[int] = []
    for ch in text:
        cp = ord(ch)
        if cp > 0xFFFF:  # 代理对，拆成两个 code unit
            cp -= 0x10000
            out.append(0xD800 + (cp >> 10))
            out.append(0xDC00 + (cp & 0x3FF))
        else:
            out.append(cp)
    return out


def rsa_encrypt_raw(text: str, modulus_hex: str, exponent_hex: str = "10001") -> str:
    """RSAUtils.encryptedString 的等价实现。"""
    m = int(modulus_hex, 16)
    e = int(exponent_hex, 16)

    # 旧版 RSAUtils 的 BigInt 按 16 位分块做进位运算，当某个 digit 溢出 16 位时，
    # 其结果偏离真实整数运算，必须逐个移植 biMultiply 才能复现。
    # 而 digit = a[k] + (a[k+1] << 8) 只有在所有字符 <= U+00FF 时才永不溢出。
    bad = [c for c in text if ord(c) > 0xFF]
    if bad:
        raise NotImplementedError(
            "密码含 U+00FF 以上的字符（如中文）："
            f"{''.join(sorted(set(bad)))!r}。"
            "旧版 Barrett BigInt 在这种输入下会溢出 16 位，当前版本不支持。"
        )

    high_index = _bi_high_index_from_hex(modulus_hex)
    chunk_size = 2 * high_index
    if chunk_size <= 0:
        raise ValueError(f"chunkSize 非法: {chunk_size} (modulus 长度 {len(modulus_hex)})")

    a = _char_codes(text)
    while len(a) % chunk_size != 0:
        a.append(0)

    blocks: list[str] = []
    for i in range(0, len(a), chunk_size):
        digits = []
        for k in range(i, i + chunk_size, 2):
            digits.append(a[k] + (a[k + 1] << 8))
        block = 0
        for j, d in enumerate(digits):
            block += d << (16 * j)
        crypt = pow(block, e, m)
        blocks.append(_bi_to_hex(crypt))

    return " ".join(blocks)


def encrypt_password(
    password: str,
    modulus_hex: str,
    exponent_hex: str = "10001",
    mac: str | None = None,
) -> str:
    """完整复刻主密码加密：encryptedPassword(password + '>' + mac)。"""
    mac = mac or "111111111"
    plain = f"{password}>{mac}"
    return rsa_encrypt_raw(plain[::-1], modulus_hex, exponent_hex)


def encrypt_operator_password(
    operator_pwd: str,
    modulus_hex: str,
    exponent_hex: str = "10001",
) -> str:
    """复刻运营商附加密码加密：encryptedPassword(operatorPwd)，不拼接 '>mac'。"""
    return rsa_encrypt_raw(operator_pwd[::-1], modulus_hex, exponent_hex)
