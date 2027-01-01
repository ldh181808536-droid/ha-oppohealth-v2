"""OPPO 欢太账号 open SDK 业务 Token 刷新（POST /api/token/refresh）。

逆向自 OPPO 健康 4.20.36 客户端（com.oplus.account.open.sdk），2026-12-31 实测：

1. 明文请求体（JSON）:
   ``{accessToken, envInfo, refreshToken, ssoid, bizk, sign, timestamp}``
   其中 ``sign = md5(按 key 不区分大小写排序的 "k=v&" 串 + "key=" + BIZK_SIGN_KEY)``；
2. 加密信封（每次请求随机）:
   - 随机 iv16 / key16
   - ``passKey = base64url(key16)``（24 字节，作为 AES-192 密钥字节）
   - 请求头 ``X-I-V = base64url(iv16)``
   - ``X-Key = base64(RSA_PKCS1(passKey))``
   - ``X-Security = base64(AES-CTR(passKey, iv16, DeviceSecurityHeader))``
   - ``X-Safety = urlencode(X-Security)``
   - ``X-Protocol = urlencode('{"key":X-Key,"iv":X-I-V,"sessionTicket":""}')``
   - 请求体 = ``base64(AES-CTR(passKey, iv16, 明文JSON))``，
     Content-Type: ``application/encrypted-json; charset=UTF-8``
3. 响应 HTTP 200 时，body 同样是 base64(AES-CTR(...))，用同一 key/iv 解密得
   ``{"success": true, "data": {"v3TokenResp": {accessToken, accessTokenExp,
   accessTokenRfAdv, refreshToken, refreshTokenExp, refreshTokenRfAdv}}}``；
   响应头 ``X-Session-Ticket`` 为本次会话票据。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import urllib.parse
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .refresh_template import (
    BIZK,
    BIZK_SIGN_KEY,
    ENV_INFO,
    REFRESH_HOST,
    REFRESH_PATH,
    RSA_PUB_B64,
    SEC_HEADER,
    STATIC_HEADERS,
)

REFRESH_TIMEOUT = 20
REFRESH_URL = f"https://{REFRESH_HOST}{REFRESH_PATH}"


class OppoTokenRefreshError(Exception):
    """refresh 请求失败（网络错误、响应异常、refresh token 失效等）。"""


@lru_cache(maxsize=1)
def _rsa_public_key():
    return serialization.load_der_public_key(base64.b64decode(RSA_PUB_B64))


def _aes_ctr(key: bytes, iv: bytes, data: bytes) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CTR(iv))
    enc = cipher.encryptor()
    return enc.update(data) + enc.finalize()


def _rsa_encrypt(data: bytes) -> bytes:
    return _rsa_public_key().encrypt(data, padding.PKCS1v15())


def build_plain_body(
    access_token: str,
    refresh_token: str,
    ssoid: str,
    env_info: str | None = None,
) -> str:
    """按 SDK 的 gson 字段顺序与签名规则拼出明文请求 JSON。"""
    fields: dict[str, Any] = {
        "accessToken": access_token,
        "envInfo": env_info or ENV_INFO,
        "refreshToken": refresh_token,
        "ssoid": str(ssoid),
        "bizk": BIZK,
        "timestamp": int(time.time() * 1000),
    }
    parts = sorted(
        (f"{k}={v}&" for k, v in fields.items() if v not in (None, "")),
        key=str.lower,
    )
    sign_src = "".join(parts)
    if not sign_src.endswith("&"):
        sign_src += "&"
    sign_src += "key=" + BIZK_SIGN_KEY
    fields["sign"] = hashlib.md5(sign_src.encode("utf-8")).hexdigest()
    ordered = {
        k: fields[k]
        for k in ("accessToken", "envInfo", "refreshToken", "ssoid", "bizk", "sign", "timestamp")
    }
    return json.dumps(ordered, separators=(",", ":"), ensure_ascii=False)


def build_envelope(
    plain: str,
) -> tuple[list[tuple[str, str]], str, bytes, bytes]:
    """生成随机信封。

    返回 (请求头列表, base64 密文体, AES 密钥字节, iv16)，后两项用于解密响应。
    """
    iv16 = os.urandom(16)
    key16 = os.urandom(16)
    passkey = base64.urlsafe_b64encode(key16).decode("ascii")  # 24 字节
    pk_bytes = passkey.encode("utf-8")
    iv_b64 = base64.urlsafe_b64encode(iv16).decode("ascii")

    x_key = base64.b64encode(_rsa_encrypt(pk_bytes)).decode("ascii")
    x_security = base64.b64encode(
        _aes_ctr(pk_bytes, iv16, SEC_HEADER.encode("utf-8"))
    ).decode("ascii")
    x_safety = urllib.parse.quote(x_security, safe="")
    proto = json.dumps(
        {"key": x_key, "iv": iv_b64, "sessionTicket": ""},
        separators=(",", ":"),
    )
    x_protocol = urllib.parse.quote(proto, safe="")
    body_b64 = base64.b64encode(
        _aes_ctr(pk_bytes, iv16, plain.encode("utf-8"))
    ).decode("ascii")

    headers: list[tuple[str, str]] = list(STATIC_HEADERS)
    headers += [
        ("X-I-V", iv_b64),
        ("X-Key", x_key),
        ("X-Security", x_security),
        ("X-Safety", x_safety),
        ("X-Protocol", x_protocol),
        ("Accept", "application/encrypted-json"),
        ("Content-Type", "application/encrypted-json; charset=UTF-8"),
    ]
    return headers, body_b64, pk_bytes, iv16


async def async_refresh_token(
    session: Any,
    access_token: str,
    refresh_token: str,
    ssoid: str,
) -> dict[str, Any]:
    """调用欢太 open SDK 刷新接口，返回规范化后的 token 信息。

    返回 dict 字段：accessToken, refreshToken, accessTokenExp, refreshTokenExp,
    accessTokenRfAdv, refreshTokenRfAdv, sessionTicket。
    失败抛 OppoTokenRefreshError。
    """
    if not access_token or not refresh_token or not ssoid:
        raise OppoTokenRefreshError("缺少 accessToken / refreshToken / ssoid")

    plain = build_plain_body(access_token, refresh_token, str(ssoid))
    headers, body_b64, pk_bytes, iv16 = build_envelope(plain)

    try:
        async with session.post(
            REFRESH_URL,
            data=body_b64.encode("utf-8"),
            headers=headers,
            timeout=REFRESH_TIMEOUT,
        ) as resp:
            status = resp.status
            resp_headers = resp.headers
            raw = await resp.read()
    except Exception as err:  # noqa: BLE001
        raise OppoTokenRefreshError(f"网络错误: {type(err).__name__}: {err}") from err

    session_ticket = resp_headers.get("X-Session-Ticket") or ""
    text = raw.decode("utf-8", "ignore").strip()
    if status != 200:
        raise OppoTokenRefreshError(f"HTTP {status}: {text[:200]}")

    try:
        decrypted = _aes_ctr(pk_bytes, iv16, base64.b64decode(text))
        payload = json.loads(decrypted.decode("utf-8"))
    except Exception as err:  # noqa: BLE001
        raise OppoTokenRefreshError(f"响应解密失败: {err}") from err

    if not isinstance(payload, dict):
        raise OppoTokenRefreshError(f"响应格式异常: {str(payload)[:200]}")

    data = payload.get("data") or {}
    v3 = data.get("v3TokenResp") if isinstance(data, dict) else None
    if not isinstance(v3, dict) or not v3.get("accessToken"):
        err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        code = err_obj.get("code") or payload.get("code")
        msg = (
            err_obj.get("message")
            or payload.get("message")
            or payload.get("msg")
            or str(payload)[:200]
        )
        raise OppoTokenRefreshError(f"刷新被拒绝: {code} {msg}")

    def _int(v: Any) -> int | None:
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    return {
        "accessToken": v3.get("accessToken"),
        "refreshToken": v3.get("refreshToken") or refresh_token,
        "accessTokenExp": _int(v3.get("accessTokenExp")),
        "refreshTokenExp": _int(v3.get("refreshTokenExp")),
        "accessTokenRfAdv": _int(v3.get("accessTokenRfAdv")),
        "refreshTokenRfAdv": _int(v3.get("refreshTokenRfAdv")),
        "sessionTicket": session_ticket,
    }
