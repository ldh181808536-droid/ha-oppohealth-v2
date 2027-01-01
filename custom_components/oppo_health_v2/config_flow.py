"""Config flow for OPPO Health (OPPO 健康) integration."""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Mapping

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    OppoHealthAuthError,
    OppoHealthClient,
    OppoHealthError,
    decode_token_user_id,
    decode_token_exp,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_REFRESH_TOKEN,
    CONF_REFRESH_TOKEN_EXP,
    CONF_SCAN_INTERVAL,
    CONF_SSOID,
    CONF_TOKEN,
    CONF_TOKEN_EXP,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .refresh import OppoTokenRefreshError, async_refresh_token

_LOGGER = logging.getLogger(__name__)


def _secret_selector() -> selector.TextSelector:
    return selector.TextSelector(
        selector.TextSelectorConfig(
            type=selector.TextSelectorType.PASSWORD, multiline=True
        )
    )


def _user_schema(default_device: str = "") -> vol.Schema:
    """凭证表单：token（必填）+ refresh_token / ssoid（可选，填了即可自动续期）+ device_id。"""
    return vol.Schema(
        {
            vol.Required(CONF_TOKEN): _secret_selector(),
            vol.Optional(CONF_REFRESH_TOKEN, default=""): _secret_selector(),
            vol.Optional(CONF_SSOID, default=""): selector.TextSelector(),
            vol.Optional(CONF_DEVICE_ID, default=default_device): selector.TextSelector(),
        }
    )


async def _async_build_credentials(
    hass: HomeAssistant,
    token: str,
    refresh_token: str,
    ssoid: str,
    device_id: str,
) -> dict[str, Any]:
    """校验凭证并生成要写入 config entry 的 data。

    有 refresh_token 时先走新版账号 SDK V3 刷新接口（适配 OPPO 健康 6.13.4，
    失败且带 ssoid 时自动回退旧版 open SDK），顺带拿到 token 有效期；
    否则按旧版 TOKEN_ 方式本地解析有效期。
    失败向上抛出 OppoTokenRefreshError / OppoHealthAuthError / OppoHealthError。
    """
    session = async_get_clientsession(hass)
    refresh_exp: int | None = None
    if refresh_token:
        info = await async_refresh_token(
            session, token, refresh_token, ssoid, device_id
        )
        token = info["accessToken"]
        refresh_token = info["refreshToken"]
        exp = info.get("accessTokenExp")
        refresh_exp = info.get("refreshTokenExp")
    else:
        exp = decode_token_exp(token)

    client = OppoHealthClient(session, token, device_id)
    await client.validate()

    data: dict[str, Any] = {
        CONF_TOKEN: token,
        CONF_DEVICE_ID: device_id,
        CONF_TOKEN_EXP: exp,
    }
    if refresh_token:
        data.update(
            {
                CONF_REFRESH_TOKEN: refresh_token,
                CONF_SSOID: ssoid,
                CONF_REFRESH_TOKEN_EXP: refresh_exp,
            }
        )
    return data


def _credential_error(err: Exception) -> str:
    if isinstance(err, OppoHealthAuthError):
        return "invalid_auth"
    if isinstance(err, OppoTokenRefreshError):
        return "cannot_connect" if "网络错误" in str(err) else "invalid_auth"
    if isinstance(err, OppoHealthError):
        return "cannot_connect"
    return "unknown"


class OppoHealthConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for OPPO Health."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """优先提供从旧版 oppo_health 一键导入凭证；也支持全新手动填写。"""
        old_entries = self.hass.config_entries.async_entries("oppo_health")
        if not old_entries:
            return await self.async_step_manual(user_input)

        if user_input is not None:
            if user_input.get("import_old", True):
                old_entry = old_entries[0]
                data = dict(old_entry.data)
                try:
                    client = OppoHealthClient(
                        async_get_clientsession(self.hass),
                        data.get(CONF_TOKEN, ""),
                        data.get(CONF_DEVICE_ID, ""),
                    )
                    await client.validate()
                except OppoHealthAuthError:
                    return self.async_show_form(
                        step_id="user",
                        data_schema=vol.Schema(
                            {vol.Required("import_old", default=True): selector.BooleanSelector()}
                        ),
                        errors={"base": "invalid_auth"},
                        description_placeholders={"old_title": old_entry.title},
                    )
                except OppoHealthError:
                    # 云端偶尔不可达时不阻塞导入，后续轮询会重试
                    pass
                uid = (
                    old_entry.unique_id
                    or str(data.get(CONF_SSOID) or "")
                    or decode_token_user_id(data.get(CONF_TOKEN, ""))
                    or hashlib.sha256(str(data.get(CONF_TOKEN, "")).encode()).hexdigest()[:12]
                )
                await self.async_set_unique_id(uid)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"OPPO 健康 v2 ({uid})",
                    data=data,
                    options=dict(old_entry.options),
                )
            return await self.async_step_manual()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required("import_old", default=True): selector.BooleanSelector()}
            ),
            description_placeholders={"old_title": old_entries[0].title},
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            refresh_token = (user_input.get(CONF_REFRESH_TOKEN) or "").strip()
            ssoid = (user_input.get(CONF_SSOID) or "").strip()
            device_id = (user_input.get(CONF_DEVICE_ID) or "").strip()
            try:
                data = await _async_build_credentials(
                    self.hass, token, refresh_token, ssoid, device_id
                )
            except OppoTokenRefreshError as err:
                _LOGGER.warning("OPPO 健康 v2 refresh 校验失败: %s", err)
                errors["base"] = _credential_error(err)
            except OppoHealthAuthError:
                errors["base"] = "invalid_auth"
            except OppoHealthError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error during validation")
                errors["base"] = "unknown"
            else:
                uid = (
                    ssoid
                    or decode_token_user_id(token)
                    or hashlib.sha256(token.encode()).hexdigest()[:12]
                )
                await self.async_set_unique_id(uid)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"OPPO 健康 v2 ({uid})",
                    data=data,
                )
        return self.async_show_form(
            step_id="manual", data_schema=_user_schema(), errors=errors
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]):
        """Triggered when token expires."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None):
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            refresh_token = (user_input.get(CONF_REFRESH_TOKEN) or "").strip()
            ssoid = (user_input.get(CONF_SSOID) or "").strip()
            device_id = (
                user_input.get(CONF_DEVICE_ID) or entry.data.get(CONF_DEVICE_ID, "")
            ).strip()
            try:
                data = await _async_build_credentials(
                    self.hass, token, refresh_token, ssoid, device_id
                )
            except OppoTokenRefreshError as err:
                _LOGGER.warning("OPPO 健康 refresh 校验失败: %s", err)
                errors["base"] = _credential_error(err)
            except OppoHealthAuthError:
                errors["base"] = "invalid_auth"
            except OppoHealthError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error during reauth")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data={**entry.data, **data},
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_user_schema(entry.data.get(CONF_DEVICE_ID, "")),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OppoHealthOptionsFlow()


class OppoHealthOptionsFlow(config_entries.OptionsFlow):
    """Options flow: scan interval + 更新凭证（粘贴新 token / refresh token / ssoid）。"""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            new_data = dict(entry.data)
            token = (user_input.get(CONF_TOKEN) or "").strip()
            refresh_token = (user_input.get(CONF_REFRESH_TOKEN) or "").strip()
            ssoid = (user_input.get(CONF_SSOID) or "").strip()
            device_id = (
                user_input.get(CONF_DEVICE_ID)
                if user_input.get(CONF_DEVICE_ID) is not None
                else entry.data.get(CONF_DEVICE_ID, "")
            ).strip()
            if token or refresh_token or ssoid:
                # 留空的凭证字段沿用旧值
                token = token or entry.data.get(CONF_TOKEN, "")
                refresh_token = refresh_token or entry.data.get(CONF_REFRESH_TOKEN, "")
                ssoid = ssoid or str(entry.data.get(CONF_SSOID) or "")
                try:
                    new_data = {
                        **new_data,
                        **await _async_build_credentials(
                            self.hass, token, refresh_token, ssoid, device_id
                        ),
                    }
                except OppoTokenRefreshError as err:
                    _LOGGER.warning("OPPO 健康 refresh 校验失败: %s", err)
                    errors["base"] = _credential_error(err)
                except OppoHealthAuthError:
                    errors["base"] = "invalid_auth"
                except OppoHealthError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error updating credentials")
                    errors["base"] = "unknown"
            else:
                new_data[CONF_DEVICE_ID] = device_id

            if not errors:
                self.hass.config_entries.async_update_entry(entry, data=new_data)
                return self.async_create_entry(
                    title="", data={CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL]}
                )

        options = entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=60,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="秒",
                    )
                ),
                vol.Optional(CONF_TOKEN, default=""): _secret_selector(),
                vol.Optional(CONF_REFRESH_TOKEN, default=""): _secret_selector(),
                vol.Optional(CONF_SSOID, default=""): selector.TextSelector(),
                vol.Optional(
                    CONF_DEVICE_ID, default=entry.data.get(CONF_DEVICE_ID, "")
                ): selector.TextSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
