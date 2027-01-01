"""OPPO 欢太账号 Token 刷新（适配 OPPO 健康 6.13.4 / 新版账号 SDK）。

OPPO 健康 6.13.4 已移除旧版 ``com.oplus.account.open.sdk`` 的
``uc-client-cn.heytapmobi.com/api/token/refresh`` 刷新通道，改为新版基础账号 SDK 的
V3 刷新接口（实时抓包/反编译 + 实测通过，2027-01-01）：

``POST https://client-uc.heytapmobi.com/authorization/v1/token/refresh``

1. 明文请求体（JSON）::

       {"envInfo":"{\"bizAppId\":\"30129205\",\"bizAppKey\":\"...\",
       \"bizPkgName\":\"com.heytap.health\",\"bizPkgNameSign\":\"...\",
       \"deviceId\":\"...\",\"envParam\":\"...\"}"}

   ``envInfo`` 为 AcEnvInfo 的 JSON 字符串，字段顺序固定；
2. 请求签名（拦截器 ``com.oplus.account.netrequest.intercepter.g``）：
   - ``requestBody = md5(明文请求体 UTF-8)``（小写十六进制）
   - 待签串 = ``requestBody=<md5>&requestTime=<毫秒>&signAlgorithm=HMAC1_SK`` + appKey
   - ``X-Sign = base64(HMAC-SHA1(appSecret, 待签串))``
   - 请求头另含 ``X-Envelope-Version: V1``、``X-Sign-Key``/``X-App-AcAppKey``=appKey、
     ``X-Sign-Algorithm: HMAC1_SK``、``X-RequestTime``、``X-Token``、``X-AcRefreshToken``、
     ``X-Biz-AppId``、``X-Biz-AppKey``、``X-Biz-TraceId``；
3. 请求体加密信封（拦截器 ``com.oplus.account.netrequest.intercepter.l``）：
   - 每次请求随机生成 AES-256 key(32B) 与 IV(16B)，``AES/CTR/NoPadding`` 加密明文；
   - RSA 公钥（与旧版 open SDK 相同的 1024 位公钥）用
     ``RSA/NONE/OAEPPadding``（OAEP-SHA1/MGF1-SHA1）分别加密 key 与 IV；
   - 最终请求体 = ``base64(RSA(key)) + "." + base64(RSA(iv)) + "." + base64(AES-CTR(明文))``，
     Content-Type: ``application/json; charset=UTF-8``；
4. 响应体为 ``base64(AES-CTR(响应明文))``，用同一 key/iv 解密得::

       {"code":200,"data":{"deviceId":"...","v3TokenResp":{
         "accessToken":"ACCESS_...","accessTokenExp":...,
         "refreshToken":"REFRESH_...","refreshTokenExp":...,
         "accessTokenRfAdv":...,"refreshTokenRfAdv":...}}}

若新版接口调用失败且凭证中带有 ``ssoid``，自动回退到旧版 open SDK 刷新接口
``POST https://uc-client-cn.heytapmobi.com/api/token/refresh``（兼容旧凭证）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.parse
import uuid
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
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

_LOGGER = logging.getLogger(__name__)

REFRESH_TIMEOUT = 20
# 旧版 open SDK（仅作 fallback）
REFRESH_URL = f"https://{REFRESH_HOST}{REFRESH_PATH}"

# 新版基础账号 SDK（com.oplus.accountsdk）刷新配置，逆向自 6.13.4 APK：
# v41.a.IDSDK_K / IDSDK_S 经 h.c() XOR 8 解码；业务 appId/appKey 与旧版 open SDK 相同。
ACCOUNT_REFRESH_URL = "https://client-uc.heytapmobi.com/authorization/v1/token/refresh"
ACCOUNT_APP_K = "6467ea8eae284b735ddaf32d0f33c482"
ACCOUNT_APP_SECRET = "a12f43de42dad8445bd60168091b014a"
ACCOUNT_ENVELOPE_VERSION = "V1"
ACCOUNT_SIGN_ALGORITHM = "HMAC1_SK"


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


def _rsa_oaep_encrypt(data: bytes) -> bytes:
    # Java: Cipher.getInstance("RSA/NONE/OAEPPadding")，默认 OAEPWithSHA-1AndMGF1Padding
    return _rsa_public_key().encrypt(
        data,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA1()),
            algorithm=hashes.SHA1(),
            label=None,
        ),
    )


# ============================================================================
# 新版基础账号 SDK V3 刷新
# ============================================================================
def _build_account_env_info(device_id: str = "") -> str:
    """构造 AcEnvInfo JSON 字符串；deviceId 使用账号登录态里的设备 ID。"""
    env = json.loads(ENV_INFO)
    if device_id:
        env["deviceId"] = device_id
    # 字段顺序与 AcEnvInfo 声明一致，Gson 序列化为紧凑 JSON
    ordered = {
        "bizAppId": env.get("bizAppId", ""),
        "bizAppKey": env.get("bizAppKey", ""),
        "bizPkgName": env.get("bizPkgName", ""),
        "bizPkgNameSign": env.get("bizPkgNameSign", ""),
        "deviceId": env.get("deviceId", ""),
        "envParam": env.get("envParam", ""),
    }
    return json.dumps(ordered, separators=(",", ":"), ensure_ascii=False)


def build_v3_plain_body(refresh_token: str, device_id: str = "") -> str:
    """AcRefreshTokenRequest{envInfo: JSON 字符串} 的紧凑 JSON。"""
    env_info = _build_account_env_info(device_id)
    return json.dumps({"envInfo": env_info}, separators=(",", ":"), ensure_ascii=False)


def build_v3_request(
    access_token: str,
    refresh_token: str,
    plain: str,
    device_id: str = "",
) -> tuple[dict[str, str], str, bytes, bytes]:
    """生成新版账号 SDK 刷新请求。

    返回 (请求头, 信封密文体, AES 密钥字节, iv16)，后两项用于解密响应。
    """
    env = json.loads(_build_account_env_info(device_id))
    ts = str(int(time.time() * 1000))
    request_body = hashlib.md5(plain.encode("utf-8")).hexdigest()
    sign_src = (
        f"requestBody={request_body}&requestTime={ts}"
        f"&signAlgorithm={ACCOUNT_SIGN_ALGORITHM}{ACCOUNT_APP_K}"
    )
    sign = base64.b64encode(
        hmac.new(
            ACCOUNT_APP_SECRET.encode("utf-8"),
            sign_src.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("ascii")

    key = os.urandom(32)
    iv = os.urandom(16)
    cipher = Cipher(algorithms.AES(key), modes.CTR(iv))
    enc = cipher.encryptor()
    ciphertext = enc.update(plain.encode("utf-8")) + enc.finalize()
    envelope = ".".join(
        (
            base64.b64encode(_rsa_oaep_encrypt(key)).decode("ascii"),
            base64.b64encode(_rsa_oaep_encrypt(iv)).decode("ascii"),
            base64.b64encode(ciphertext).decode("ascii"),
        )
    )

    headers: dict[str, str] = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept-Language": "zh-CN",
        "X-Token": access_token,
        "X-AcRefreshToken": refresh_token,
        "X-Biz-AppId": env.get("bizAppId", ""),
        "X-Biz-AppKey": env.get("bizAppKey", ""),
        "X-Biz-TraceId": uuid.uuid4().hex,
        "X-Sys-DUID": "",
        "X-Envelope-Version": ACCOUNT_ENVELOPE_VERSION,
        "X-Sign-Key": ACCOUNT_APP_K,
        "X-App-AcAppKey": ACCOUNT_APP_K,
        "X-Sign-Algorithm": ACCOUNT_SIGN_ALGORITHM,
        "X-RequestTime": ts,
        "X-Sign": sign,
    }
    return headers, envelope, key, iv


def _normalize_v3_payload(payload: Any, fallback_refresh: str) -> dict[str, Any]:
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
        "refreshToken": v3.get("refreshToken") or fallback_refresh,
        "accessTokenExp": _int(v3.get("accessTokenExp")),
        "refreshTokenExp": _int(v3.get("refreshTokenExp")),
        "accessTokenRfAdv": _int(v3.get("accessTokenRfAdv")),
        "refreshTokenRfAdv": _int(v3.get("refreshTokenRfAdv")),
        "sessionTicket": "",
        "mechanism": "account_v3",
    }


async def _async_refresh_v3(
    session: Any,
    access_token: str,
    refresh_token: str,
    device_id: str = "",
) -> dict[str, Any]:
    """新版账号 SDK V3 刷新接口。失败抛 OppoTokenRefreshError。"""
    if not access_token or not refresh_token:
        raise OppoTokenRefreshError("缺少 accessToken / refreshToken")

    plain = build_v3_plain_body(refresh_token, device_id)
    headers, envelope, key, iv = build_v3_request(
        access_token, refresh_token, plain, device_id
    )
    try:
        async with session.post(
            ACCOUNT_REFRESH_URL,
            data=envelope.encode("ascii"),
            headers=headers,
            timeout=REFRESH_TIMEOUT,
        ) as resp:
            status = resp.status
            raw = await resp.read()
    except Exception as err:  # noqa: BLE001
        raise OppoTokenRefreshError(
            f"网络错误: {type(err).__name__}: {err}"
        ) from err

    text = raw.decode("utf-8", "ignore").strip()
    if status != 200:
        raise OppoTokenRefreshError(f"HTTP {status}: {text[:200]}")

    try:
        cipher = Cipher(algorithms.AES(key), modes.CTR(iv))
        dec = cipher.decryptor()
        decrypted = dec.update(base64.b64decode(text)) + dec.finalize()
        payload = json.loads(decrypted.decode("utf-8"))
    except Exception as err:  # noqa: BLE001
        raise OppoTokenRefreshError(f"响应解密失败: {err}") from err

    return _normalize_v3_payload(payload, refresh_token)


# ============================================================================
# 旧版 open SDK 刷新（fallback）
# ============================================================================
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
    """生成旧版 open SDK 随机信封。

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


async def _async_refresh_legacy(
    session: Any,
    access_token: str,
    refresh_token: str,
    ssoid: str,
) -> dict[str, Any]:
    """旧版 open SDK 刷新接口（uc-client-cn.heytapmobi.com）。"""
    if not access_token or not refresh_token or not ssoid:
        raise OppoTokenRefreshError("旧版刷新缺少 accessToken / refreshToken / ssoid")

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

    info = _normalize_v3_payload(payload, refresh_token)
    info["sessionTicket"] = session_ticket
    info["mechanism"] = "open_sdk_legacy"
    return info


# ============================================================================
# 对外入口：新版优先，旧版兜底
# ============================================================================
async def async_refresh_token(
    session: Any,
    access_token: str,
    refresh_token: str,
    ssoid: str = "",
    device_id: str = "",
) -> dict[str, Any]:
    """刷新 token，优先新版账号 SDK V3 接口，失败且具备 ssoid 时回退旧版接口。

    返回 dict 字段：accessToken, refreshToken, accessTokenExp, refreshTokenExp,
    accessTokenRfAdv, refreshTokenRfAdv, sessionTicket, mechanism。
    失败抛 OppoTokenRefreshError。
    """
    if not access_token or not refresh_token:
        raise OppoTokenRefreshError("缺少 accessToken / refreshToken")

    try:
        return await _async_refresh_v3(session, access_token, refresh_token, device_id)
    except OppoTokenRefreshError as v3_err:
        if not ssoid:
            raise
        _LOGGER.debug("新版账号 SDK 刷新失败，回退旧版 open SDK：%s", v3_err)
        try:
            return await _async_refresh_legacy(
                session, access_token, refresh_token, str(ssoid)
            )
        except OppoTokenRefreshError as legacy_err:
            raise OppoTokenRefreshError(
                f"新版账号 SDK 刷新失败: {v3_err}; 旧版 open SDK 刷新失败: {legacy_err}"
            ) from legacy_err
