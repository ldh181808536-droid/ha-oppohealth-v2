"""OPPO 健康 v2（新版 App 6.13.4 接口）云端 API 客户端。

以 6.13.4 客户端身份发送请求（appVersion / versionName 与实际 APK 一致），
访问 v5 心率/血氧/压力/睡眠等新版数据接口。服务端当前仍接受旧手写 HMAC-SHA256
签名作为 SecKit V2Signer 的兼容通道；本集成保留该兼容签名实现，便于免原生
SecKit 环境直接调用新版云端接口。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any

import aiohttp

HOST = "https://sport.health.heytapmobi.com/sporthealth/"

APP_ID = "M2QfBThPRpGcGovBva3ENX"
APP_SECRET = "MQTtoxC3kKOvBMGiQr9zPy=="
APP_KEY_VERSION = "1732499446015"
APP_VERSION = "6130400"
VERSION_NAME = "6.13.4_39b2b02_261224"
APP_PACKAGE = "com.heytap.health"
OS_TYPE = "1"
LANG = "zh-CN"
REQUEST_TIMEOUT = 20


class OppoHealthError(Exception):
    """通用接口错误。"""


class OppoHealthAuthError(OppoHealthError):
    """token 失效或鉴权失败。"""


def decode_token_user_id(token: str) -> str | None:
    """从 TOKEN_ 后的 JWT 形态 payload 中解析账号 id（仅用于 unique_id / 展示）。"""
    try:
        raw = token.strip()
        if raw.upper().startswith("TOKEN_"):
            raw = raw[6:]
        payload_b64 = raw.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
        uid = payload.get("id")
        return str(uid) if uid else None
    except Exception:  # noqa: BLE001
        return None


def decode_token_exp(token: str) -> int | None:
    """解析 TOKEN_ JWT payload 中的 exp（毫秒时间戳），用于本地判断是否过期。"""
    try:
        raw = token.strip()
        if raw.upper().startswith("TOKEN_"):
            raw = raw[6:]
        payload_b64 = raw.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
        exp = payload.get("exp")
        if exp is None:
            return None
        exp = int(exp)
        return exp * 1000 if exp < 10_000_000_000 else exp
    except Exception:  # noqa: BLE001
        return None


class OppoHealthClient:
    """OPPO 健康云端接口客户端（异步）。"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        token: str,
        device_id: str = "",
    ) -> None:
        self._session = session
        self._token = token.strip()
        self._device_id = device_id.strip()

    @property
    def token(self) -> str:
        return self._token

    def update_token(self, token: str, device_id: str | None = None) -> None:
        """续期后热更新内存中的 token，无需重建客户端。"""
        if token:
            self._token = token.strip()
        if device_id is not None:
            self._device_id = device_id.strip()

    # ------------------------------------------------------------------ 签名
    def _build_headers(self, body: str) -> dict[str, str]:
        nonce = uuid.uuid4().hex
        ts = str(int(time.time() * 1000))
        kv: dict[str, str] = {
            "appid": APP_ID,
            "app-package": APP_PACKAGE,
            "nonce": nonce,
            "timestamp": ts,
            "appVersion": APP_VERSION,
            "os-type": OS_TYPE,
            "lang": LANG,
            "token": self._token,
        }
        if self._device_id:
            kv["token-auth-id"] = self._device_id
        src = (
            "&".join(f"{k}={kv[k]}" for k in sorted(kv) if kv[k])
            + "".join(body.split())
        )
        sig = base64.b64encode(
            hmac.new(APP_SECRET.encode(), src.encode(), hashlib.sha256).digest()
        ).decode()
        headers = dict(kv)
        headers.update(
            {
                "app-key-version": APP_KEY_VERSION,
                "versionName": VERSION_NAME,
                "t-route-tag": "",
                "signature": sig,
                "Content-Type": "application/json; charset=UTF-8",
            }
        )
        return headers

    # ------------------------------------------------------------------ 请求
    async def post(self, path: str, payload: dict[str, Any]) -> Any:
        """POST 并返回响应体里的 body 字段；失败抛异常。"""
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        headers = self._build_headers(body)
        try:
            async with self._session.post(
                HOST + path,
                data=body.encode("utf-8"),
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                status = resp.status
                text = await resp.text()
        except aiohttp.ClientError as err:
            raise OppoHealthError(f"网络错误: {err}") from err
        except TimeoutError as err:
            raise OppoHealthError("请求超时") from err

        if status in (401, 403):
            raise OppoHealthAuthError(f"HTTP {status}")
        try:
            data = json.loads(text)
        except ValueError as err:
            raise OppoHealthError(f"响应非 JSON (HTTP {status})") from err

        code = str(data.get("errorCode", "0"))
        if code == "0":
            return data.get("body")
        msg = data.get("message") or data.get("msg") or ""
        if code == "10101":
            raise OppoHealthAuthError(f"token 失效 ({code} {msg})")
        if code == "10103":
            raise OppoHealthError(f"鉴权/参数校验失败 ({code} {msg})")
        raise OppoHealthError(f"{path} 失败: errorCode={code} {msg}")

    # ------------------------------------------------------------ 常用快捷方法
    async def validate(self) -> None:
        """轻量校验 token 是否可用。"""
        await self.post("v1/c2s/switch/querySwitchStatus", {"switchType": 46})
