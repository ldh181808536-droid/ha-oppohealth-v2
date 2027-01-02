"""DataUpdateCoordinator for OPPO Health v2 (6.13.4 cloud interfaces)."""

from __future__ import annotations

import json
import logging
import random
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import OppoHealthAuthError, OppoHealthClient, OppoHealthError, decode_token_exp
from .const import (
    CONF_DEVICE_ID,
    CONF_REFRESH_TOKEN,
    CONF_REFRESH_TOKEN_EXP,
    CONF_SSOID,
    CONF_TOKEN,
    CONF_TOKEN_EXP,
    DOMAIN,
    LOOKBACK_DAYS,
    RANDOM_SCAN_INTERVAL_MAX,
    RANDOM_SCAN_INTERVAL_MIN,
    STEPS_SCAN_INTERVAL_MAX,
    STEPS_SCAN_INTERVAL_MIN,
    REFRESH_RETRY_INTERVAL_MS,
    REFRESH_TOKEN_AHEAD_MS,
    TOKEN_REFRESH_AHEAD_MS,
)
from .refresh import OppoTokenRefreshError, async_refresh_token

_LOGGER = logging.getLogger(__name__)

# 步数记录里 display==1 的行才是各来源（手机/手表等）的展示行，负数 sportMode 是内部合并行
_STEPS_PATHS = (
    "v2/c2s/sport/steps/queryStepsStatVersionList",
    "v1/c2s/sport/steps/pullStatVersionPageData",
)
_SLEEP_VERSION_PATH = "v3/c2s/health/sleep/querySleepDayStatVersion"
_SLEEP_DATA_PATH = "v5/c2s/health/sleep/querySleepDayStatData"
# 心率：日统计用 StatVersionList + pullStatVersionPageData（6.13.4 APK 实际调用）
# 实时/最近一次采样用 DetailVersionList + queryHeartRateDetailData（按版本号取明细）
_HEART_RATE_PATHS = (
    "v3/c2s/health/heartRate/queryHeartRateStatVersionList",
    "v5/c2s/health/heartRate/pullStatVersionPageData",
)
_HEART_RATE_DETAIL_PATHS = (
    "v3/c2s/health/heartRate/queryHeartRateDetailVersionList",
    "v5/c2s/health/heartRate/queryHeartRateDetailData",
)
_BLOOD_OXYGEN_PATHS = (
    "v3/c2s/health/bloodOxygen/queryBloodOxygenStatVersionList",
    "v5/c2s/health/bloodOxygen/pullStatVersionPageData",
)
_BLOOD_OXYGEN_DETAIL_PATHS = (
    "v3/c2s/health/bloodOxygen/queryBloodOxygenDetailVersionList",
    "v5/c2s/health/bloodOxygen/queryBloodOxygenDetailData",
)
_STRESS_PATHS = (
    "v2/c2s/health/stress/queryStressStatVersion",
    "v5/c2s/health/stress/pullStatVersionPageData",
)
_STRESS_DETAIL_PATHS = (
    "v2/c2s/health/stress/queryStressDetailVersion",
    "v5/c2s/health/stress/queryStressDetailData",
)
# 6.13.4 新版体重接口（分页拉取）；若云端要求 SecKit 新签名导致 10103，自动回退旧 v1
_WEIGHT_PATH = "v5/c2s/health/weight/queryUserWeight"
_WEIGHT_LEGACY_PATH = "v1/c2s/health/weight/queryUserWeight"
_SLEEP_STAT_PATHS = (
    "v3/c2s/health/sleep/querySleepStatVersionList",
    "v5/c2s/health/sleep/pullStatVersionPageData",
)
_SPORT_RECORD_VERSION_PATH = "v3/c2s/sport/data/querySportRecordVersion"
_SPORT_RECORD_DATA_PATH = "v5/c2s/sport/data/queryFileSportRecordData"
# 用户运动目标（goalType=0 为步数目标，App 修改目标后立即生效）
_GOAL_PATH = "v2/c2s/sport/goal/queryUserGoal"

# 睡眠得分只在「睡眠统计」里有，且不是每晚都有；回看 30 天找最近一次非 0 得分
SLEEP_SCORE_LOOKBACK_DAYS = 30
# 运动记录比较稀疏（可能几个月才练一次），回看 1 年
SPORT_LOOKBACK_DAYS = 365
SPORT_RECENT_MAX = 5


def _today_key() -> int:
    """本地日期 -> YYYYMMDD 整数，与云端 date 字段一致。"""
    lt = time.localtime()
    return lt.tm_year * 10000 + lt.tm_mon * 100 + lt.tm_mday


class OppoHealthDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """轮询 OPPO 健康云端数据。"""

    @staticmethod
    def _random_scan_interval() -> timedelta:
        """随机全量刷新间隔：21～42 分钟（每轮全量刷新后重新抽取）。"""
        seconds = random.randint(RANDOM_SCAN_INTERVAL_MIN, RANDOM_SCAN_INTERVAL_MAX)
        _LOGGER.debug("OPPO 健康 v2 下次全量刷新间隔 %d 秒（%.1f 分钟）", seconds, seconds / 60)
        return timedelta(seconds=seconds)

    @staticmethod
    def _random_steps_interval() -> timedelta:
        """随机轻量步数刷新间隔：4～7 分钟。"""
        seconds = random.randint(STEPS_SCAN_INTERVAL_MIN, STEPS_SCAN_INTERVAL_MAX)
        _LOGGER.debug("OPPO 健康 v2 下次步数刷新间隔 %d 秒（%.1f 分钟）", seconds, seconds / 60)
        return timedelta(seconds=seconds)

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=self._random_steps_interval(),
            config_entry=entry,
        )
        # 下次全量刷新时间戳（毫秒）；0 表示启动后第一次必须全量刷新
        self._next_full_refresh = 0
        self._hass = hass
        self._entry = entry
        self._session = async_get_clientsession(hass)
        # 记录进入本协程时的 options 快照：用于区分「改配置需重载」和「仅刷新凭证数据」
        self.options_snapshot = dict(entry.options)
        self.client = OppoHealthClient(
            self._session,
            entry.data[CONF_TOKEN],
            entry.data.get(CONF_DEVICE_ID, ""),
        )
        self._refresh_token = entry.data.get(CONF_REFRESH_TOKEN, "") or ""
        self._ssoid = str(entry.data.get(CONF_SSOID) or "")
        self._token_exp: int | None = (
            int(entry.data[CONF_TOKEN_EXP])
            if entry.data.get(CONF_TOKEN_EXP)
            else decode_token_exp(entry.data[CONF_TOKEN])
        )
        self._refresh_token_exp: int | None = (
            int(entry.data[CONF_REFRESH_TOKEN_EXP])
            if entry.data.get(CONF_REFRESH_TOKEN_EXP)
            else None
        )
        self._last_refresh_attempt: int | None = None

    # ------------------------------------------------------------ 自动续期
    @property
    def _can_refresh(self) -> bool:
        # 新版账号 SDK V3 刷新只需要 accessToken + refreshToken；ssoid 仅旧版回退需要
        return bool(self._refresh_token)

    def _needs_refresh(self, now_ms: int) -> bool:
        return (
            self._can_refresh
            and self._token_exp is not None
            and now_ms >= self._token_exp - TOKEN_REFRESH_AHEAD_MS
        )

    async def _async_refresh_tokens(self, now_ms: int) -> bool:
        """调用欢太账号刷新接口（新版 V3 优先、旧版兜底）；成功返回 True 并写回 config entry。"""
        if not self._can_refresh:
            return False
        if (
            self._refresh_token_exp is not None
            and now_ms >= self._refresh_token_exp - REFRESH_TOKEN_AHEAD_MS
        ):
            _LOGGER.warning("OPPO 健康 refresh token 已过期，无法自动续期，需要重新登录")
            return False

        self._last_refresh_attempt = now_ms
        old_token = self.client.token
        try:
            info = await async_refresh_token(
                self._session,
                old_token,
                self._refresh_token,
                self._ssoid,
                self._entry.data.get(CONF_DEVICE_ID, ""),
            )
        except OppoTokenRefreshError as err:
            _LOGGER.warning("OPPO 健康 token 刷新失败: %s", err)
            return False
        except Exception:  # noqa: BLE001
            _LOGGER.exception("OPPO 健康 token 刷新异常")
            return False

        rotated = info["accessToken"] != old_token
        self._refresh_token = info.get("refreshToken") or self._refresh_token
        if info.get("accessTokenExp"):
            self._token_exp = int(info["accessTokenExp"])
        if info.get("refreshTokenExp"):
            self._refresh_token_exp = int(info["refreshTokenExp"])
        self.client.update_token(info["accessToken"])

        new_data = {
            **self._entry.data,
            CONF_TOKEN: info["accessToken"],
            CONF_REFRESH_TOKEN: self._refresh_token,
            CONF_SSOID: self._ssoid,
            CONF_TOKEN_EXP: self._token_exp,
            CONF_REFRESH_TOKEN_EXP: self._refresh_token_exp,
        }
        # 仅更新 data；更新监听器会对比 options 快照，不会触发重载
        self._hass.config_entries.async_update_entry(self._entry, data=new_data)
        exp_txt = (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(self._token_exp / 1000))
            if self._token_exp
            else "未知"
        )
        _LOGGER.info(
            "OPPO 健康 token 刷新成功（%s，%s），新有效期至 %s",
            "新版账号 SDK V3" if info.get("mechanism") == "account_v3" else "旧版 open SDK",
            "服务端已换发新 token" if rotated else "服务端未换发（未到临期窗口）",
            exp_txt,
        )
        return True

    # ------------------------------------------------------------------ 更新
    async def async_force_refresh(self) -> None:
        """手动强制全量刷新一次（忽略步数轻量刷新间隔）。"""
        self._next_full_refresh = 0
        await self.async_refresh()

    async def _async_update_data(self) -> dict[str, Any]:
        # 步数每 4～7 分钟轻量刷新一次；其余数据按 21～42 分钟随机间隔全量刷新。
        # 这样步数时效不输旧版，同时避免频繁拉取睡眠/血氧/体重等重接口。
        now_ms = int(time.time() * 1000)
        previous = self.data or {}
        data: dict[str, Any] = dict(previous)
        auth_error: OppoHealthAuthError | None = None
        full_due = self._next_full_refresh <= now_ms
        if full_due:
            self._next_full_refresh = now_ms + random.randint(
                RANDOM_SCAN_INTERVAL_MIN, RANDOM_SCAN_INTERVAL_MAX
            ) * 1000
            self.update_interval = self._random_steps_interval()
        else:
            steps_sec = random.randint(
                STEPS_SCAN_INTERVAL_MIN, STEPS_SCAN_INTERVAL_MAX
            )
            until_full = max(30, int((self._next_full_refresh - now_ms) / 1000))
            self.update_interval = timedelta(seconds=min(steps_sec, until_full))
        since = now_ms - LOOKBACK_DAYS * 86400_000

        # 距到期不足 TOKEN_REFRESH_AHEAD_MS 时先自动刷新（失败按重试间隔退避）
        refreshed = False
        if self._can_refresh and self._needs_refresh(now_ms) and (
            self._last_refresh_attempt is None
            or now_ms - self._last_refresh_attempt >= REFRESH_RETRY_INTERVAL_MS
        ):
            refreshed = await self._async_refresh_tokens(now_ms)

        # 本地先看登录凭证是否过期：过期（且刷新不成功）直接触发 HA 重新认证提示
        if self._token_exp is not None:
            days_left = round(max(0.0, (self._token_exp - now_ms) / 86_400_000), 1)
            data["account"] = {
                "days_left": days_left,
                "exp": self._token_exp,
                "refresh_exp": self._refresh_token_exp,
                "auto_refresh": self._can_refresh,
            }
            if self._token_exp <= now_ms and not refreshed:
                raise ConfigEntryAuthFailed(
                    "OPPO 健康登录凭证已过期，请重新登录 OPPO 健康 App 获取新 token"
                )
            if days_left <= 7:
                if self._can_refresh:
                    _LOGGER.warning(
                        "OPPO 健康登录凭证 %.1f 天后到期，将自动尝试刷新", days_left
                    )
                else:
                    _LOGGER.warning(
                        "OPPO 健康登录凭证 %.1f 天后到期，请提前重新登录 App 并在集成中更新 token",
                        days_left,
                    )

        if full_due:
            fetchers = (
                ("steps", lambda: self._fetch_steps(since)),
                ("sleep", lambda: self._fetch_sleep(since)),
                ("heart_rate", lambda: self._fetch_heart_rate(since)),
                ("heart_rate_live", lambda: self._fetch_live_sample(
                    since, _HEART_RATE_DETAIL_PATHS, "heartRateValue", "bpm")),
                ("blood_oxygen", lambda: self._fetch_blood_oxygen(since)),
                ("blood_oxygen_live", lambda: self._fetch_live_sample(
                    since, _BLOOD_OXYGEN_DETAIL_PATHS, "bloodOxygenSaturationValue", "spo2")),
                ("stress", lambda: self._fetch_stress(since)),
                ("stress_live", lambda: self._fetch_live_sample(
                    since, _STRESS_DETAIL_PATHS, "stressValue", "stress")),
                ("weight", self._fetch_weight),
                ("sport", self._fetch_sport),
            )
        else:
            fetchers = (("steps", lambda: self._fetch_steps(since)),)
        for key, fetcher in fetchers:
            for attempt in (0, 1):
                try:
                    result = await fetcher()
                except OppoHealthAuthError as err:
                    # 云端拒绝 token 时先尝试刷新一次再重试
                    if attempt == 0 and self._can_refresh and not refreshed:
                        refreshed = await self._async_refresh_tokens(now_ms)
                        if refreshed:
                            continue
                    auth_error = err
                    break
                except OppoHealthError as err:
                    _LOGGER.warning("拉取 %s 数据失败: %s", key, err)
                    result = previous.get(key)
                    break
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("解析 %s 数据失败", key)
                    result = previous.get(key)
                    break
                else:
                    break
            if auth_error is not None:
                break
            if result is not None:
                data[key] = result

        if auth_error is not None:
            raise ConfigEntryAuthFailed(str(auth_error)) from auth_error
        # 全部失败时保留旧数据，避免实体变 unknown
        return data if data else previous

    # ------------------------------------------------------------ 通用小工具
    @staticmethod
    async def _versions_since(client: OppoHealthClient, path: str, since: int) -> list[int]:
        body = await client.post(path, {"modifiedTimestamp": since, "queryFlag": 0})
        values = (body or {}).get("modifiedTimestampList") or []
        return sorted(int(v) for v in values)

    @staticmethod
    async def _pull_by_version_range(
        client: OppoHealthClient, path: str, versions: list[int]
    ) -> list[dict[str, Any]]:
        # 实测云端 startModifiedTimestamp 为闭区间、endModifiedTimestamp 为开区间：
        # 直接传 versions[-1] 会漏掉最新版本对应的行（当天最新统计/合并行），必须 +1ms。
        base = {
            "startModifiedTimestamp": versions[0],
            "endModifiedTimestamp": versions[-1] + 1,
        }
        body = await client.post(path, base)
        data = body if isinstance(body, dict) else {}
        rows: list[dict[str, Any]] = list(data.get("dataList") or [])
        # hasMore=1 时用 page 参数继续翻页（实测 v1/c2s/sport/steps/pullStatVersionPageData 支持）
        page = 1
        while data.get("hasMore") and page < 50:
            page += 1
            body = await client.post(path, {**base, "page": page})
            data = body if isinstance(body, dict) else {}
            batch = data.get("dataList") or []
            rows.extend(batch)
            if not batch:
                break
        if data.get("hasMore"):
            _LOGGER.warning("%s 分页超过上限，数据可能不完整", path)
        return rows

    # ------------------------------------------------------------------ 步数
    async def _fetch_goal(self) -> int | None:
        """从目标接口取步数目标（goalType=0），App 修改目标后立即生效。"""
        try:
            body = await self.client.post(_GOAL_PATH, {})
        except OppoHealthError as err:
            _LOGGER.debug("读取步数目标失败: %s", err)
            return None
        for item in body or []:
            if item.get("goalType") == 0 and item.get("goalStr"):
                try:
                    return int(item["goalStr"])
                except (TypeError, ValueError):
                    return None
        return None

    async def _fetch_steps(self, since: int) -> dict[str, Any] | None:
        versions = await self._versions_since(self.client, _STEPS_PATHS[0], since)
        if not versions:
            return None
        rows = await self._pull_by_version_range(self.client, _STEPS_PATHS[1], versions)

        # 每天两组口径：
        # - merged：负数 sportMode（display=0）是云端去重后的日合计行，与 App 显示一致
        # - summed：display=1 各来源行直接累加（合并行尚未生成时的回退口径）
        merged: dict[int, dict[str, float]] = {}
        summed: dict[int, dict[str, float]] = {}
        merged_wm: dict[int, int] = {}   # totalWorkoutMinutes：锻炼分钟（-4 行为 0，-2 行才有值）
        merged_mt: dict[int, int] = {}   # totalMoveAboutTimes：活动次数
        summed_wm: dict[int, int] = {}
        summed_mt: dict[int, int] = {}
        row_goal: dict[int, int] = {}
        row_cal_goal: dict[int, int] = {}
        for row in rows:
            day = row.get("date")
            if not day:
                continue
            day = int(day)
            rec = {
                "steps": int(row.get("totalSteps") or 0),
                "distance_m": float(row.get("totalDistance") or 0),
                "calories_kcal": float(row.get("totalCalories") or 0) / 1000.0,
                "active_ms": float(row.get("totalDuration") or 0),
            }
            if row.get("currentDayStepsGoal"):
                row_goal[day] = int(row["currentDayStepsGoal"])
            if row.get("currentDayCaloriesGoal"):
                row_cal_goal[day] = int(row["currentDayCaloriesGoal"])
            wm = int(row.get("totalWorkoutMinutes") or 0)
            mt = int(row.get("totalMoveAboutTimes") or 0)
            try:
                sport_mode = int(row.get("sportMode") or 0)
            except (TypeError, ValueError):
                sport_mode = 0
            if sport_mode < 0:
                # 合并行可能同天多条（-2/-3/-4），取步数最大的一条作为该天合计；
                # 锻炼分钟/活动次数在 -4 行里恒为 0，单独取各合并行的最大值
                if day not in merged or rec["steps"] > merged[day]["steps"]:
                    merged[day] = rec
                merged_wm[day] = max(merged_wm.get(day, 0), wm)
                merged_mt[day] = max(merged_mt.get(day, 0), mt)
            elif row.get("display") in (1, True):
                bucket = summed.setdefault(
                    day, {"steps": 0, "distance_m": 0.0, "calories_kcal": 0.0, "active_ms": 0.0}
                )
                for k, v in rec.items():
                    bucket[k] += v
                summed_wm[day] = summed_wm.get(day, 0) + wm
                summed_mt[day] = summed_mt.get(day, 0) + mt

        today = _today_key()
        if not merged and not summed:
            return None
        bucket = merged.get(today) or summed.get(today) or {
            "steps": 0, "distance_m": 0.0, "calories_kcal": 0.0, "active_ms": 0.0
        }
        workout_minutes = (merged_wm.get(today) if today in merged else summed_wm.get(today)) or 0
        move_times = (merged_mt.get(today) if today in merged else summed_mt.get(today)) or 0
        calories_goal = (row_cal_goal.get(today) or 0) / 1000.0 or None
        # 防倒退：云端合并过程中会临时摘掉部分来源行，导致当天合计瞬时变小。
        # App 端当天步数只增不减，这里与 App 对齐：同一天内不回退到更小的值。
        prev = (self.data or {}).get("steps") or {}
        if prev.get("date") == today:
            prev_steps = int(prev.get("steps") or 0)
            if prev_steps and bucket["steps"] < prev_steps:
                bucket = {
                    "steps": prev_steps,
                    "distance_m": float(prev.get("distance_km") or 0) * 1000.0,
                    "calories_kcal": float(prev.get("calories_kcal") or 0),
                    "active_ms": float(prev.get("active_minutes") or 0) * 60000.0,
                }
                workout_minutes = max(workout_minutes, int(prev.get("workout_minutes") or 0))
                move_times = max(move_times, int(prev.get("move_times") or 0))
        goal = await self._fetch_goal()
        if goal is None:
            goal = row_goal.get(today) or (row_goal[max(row_goal)] if row_goal else None)
        return {
            "date": today,
            "steps": int(bucket["steps"]),
            "distance_km": round(bucket["distance_m"] / 1000.0, 2),
            "calories_kcal": round(bucket["calories_kcal"], 1),
            "active_minutes": round(bucket["active_ms"] / 60000.0, 1),
            "workout_minutes": workout_minutes,
            "move_times": move_times,
            "calories_goal": calories_goal,
            "goal": goal,
        }

    # ------------------------------------------------------------------ 睡眠
    async def _fetch_sleep(self, since: int) -> dict[str, Any] | None:
        versions = await self._versions_since(self.client, _SLEEP_VERSION_PATH, since)
        if not versions:
            return None
        best: dict[str, Any] | None = None
        for version in versions[-3:]:
            body = await self.client.post(
                _SLEEP_DATA_PATH, {"modifiedTimestamp": version}
            )
            for rec in body or []:
                if best is None or (rec.get("date") or 0) > (best.get("date") or 0):
                    best = rec
        if not best:
            return None
        score_rec = await self._fetch_sleep_score()
        score = (score_rec or {}).get("score") or best.get("score") or None
        return {
            "date": best.get("date"),
            "sleep_in": best.get("sleepInTime"),
            "sleep_out": best.get("sleepOutTime"),
            "total_min": best.get("totalSleepTime"),
            "deep_min": best.get("totalDeepSleepTime"),
            "light_min": best.get("totalLightlySleepTime"),
            "rem_min": best.get("totalREMSleepTime"),
            "wake_min": best.get("totalWakeTime"),
            "score": score,
            "score_date": (score_rec or {}).get("date"),
        }

    async def _fetch_sleep_score(self) -> dict[str, Any] | None:
        """睡眠得分在 SleepStat（睡眠统计）里：取最近一次非 0 得分。"""
        since = int(time.time() * 1000) - SLEEP_SCORE_LOOKBACK_DAYS * 86400_000
        versions = await self._versions_since(self.client, _SLEEP_STAT_PATHS[0], since)
        if not versions:
            return None
        rows = await self._pull_by_version_range(self.client, _SLEEP_STAT_PATHS[1], versions)
        best: dict[str, Any] | None = None
        for row in rows:
            score = row.get("sleepScore") or row.get("checkedSleepScore") or 0
            if score > 0 and (
                best is None or (row.get("date") or 0) > (best.get("date") or 0)
            ):
                best = {
                    "date": row.get("date"),
                    "score": int(score),
                    "total_min": row.get("totalSleepTime"),
                }
        return best

    # ------------------------------------------------------------------ 心率 / 血氧 / 压力
    @staticmethod
    def _latest_stat_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """取不晚于今天的最大 date 行，避免异常日期行把当天数据顶掉。"""
        today = _today_key()
        valid = [
            r for r in rows
            if r.get("date") is not None and int(r["date"]) <= today
        ]
        return max(valid or rows, key=lambda r: r.get("date") or 0)

    async def _fetch_live_sample(
        self,
        since: int,
        paths: tuple[str, str],
        value_key: str,
        field: str,
    ) -> dict[str, Any] | None:
        """明细同步：VersionList 取版本 -> query*DetailData 按版本取明细，取最新采样。

        对应 6.13.4 APK 的 SyncHeartRateStateData / SyncStressData / SyncSpo2Data；
        App 首页心率、压力、血氧数字来自这份本地明细的最新一条，而不是日统计。
        """
        versions = await self._versions_since(self.client, paths[0], since)
        if not versions:
            return None
        best: dict[str, Any] | None = None
        for version in versions[-2:]:
            body = await self.client.post(paths[1], {"modifiedTimestamp": version})
            for rec in body or []:
                if not isinstance(rec, dict):
                    continue
                if rec.get("display") in (0, False) or rec.get(value_key) is None:
                    continue
                ts = int(rec.get("dataCreatedTimestamp") or 0)
                if best is None or ts > int(best.get("dataCreatedTimestamp") or 0):
                    best = rec
        if best is None:
            return None
        ts = int(best.get("dataCreatedTimestamp") or 0)
        date_key = None
        if ts:
            lt = time.localtime(ts / 1000)
            date_key = lt.tm_year * 10000 + lt.tm_mon * 100 + lt.tm_mday
        return {
            field: best.get(value_key),
            "time": ts or None,
            "date": date_key,
        }

    async def _fetch_heart_rate(self, since: int) -> dict[str, Any] | None:
        versions = await self._versions_since(self.client, _HEART_RATE_PATHS[0], since)
        if not versions:
            return None
        rows = await self._pull_by_version_range(self.client, _HEART_RATE_PATHS[1], versions)
        if not rows:
            return None
        rec = self._latest_stat_row(rows)
        return {
            "date": rec.get("date"),
            "avg": rec.get("averageHeartRate"),
            "min": rec.get("minHeartRate"),
            "max": rec.get("maxHeartRate"),
            "rest": rec.get("restHeartRate"),
        }

    async def _fetch_blood_oxygen(self, since: int) -> dict[str, Any] | None:
        versions = await self._versions_since(self.client, _BLOOD_OXYGEN_PATHS[0], since)
        if not versions:
            return None
        rows = await self._pull_by_version_range(
            self.client, _BLOOD_OXYGEN_PATHS[1], versions
        )
        if not rows:
            return None
        rec = self._latest_stat_row(rows)
        return {
            "date": rec.get("date"),
            "avg": rec.get("averageBloodOxygenSaturation"),
            "min": rec.get("minBloodOxygenSaturation"),
            "max": rec.get("maxBloodOxygenSaturation"),
        }

    async def _fetch_stress(self, since: int) -> dict[str, Any] | None:
        versions = await self._versions_since(self.client, _STRESS_PATHS[0], since)
        if not versions:
            return None
        rows = await self._pull_by_version_range(self.client, _STRESS_PATHS[1], versions)
        if not rows:
            return None
        rec = self._latest_stat_row(rows)
        return {
            "date": rec.get("date"),
            "avg": rec.get("averageStress"),
            "min": rec.get("minStress"),
            "max": rec.get("maxStress"),
        }

    # ------------------------------------------------------------------ 体重
    async def _fetch_weight(self) -> dict[str, Any] | None:
        """优先调用新版 v5 分页接口，签名不兼容时回退 v1 体重接口。"""
        rows: list[dict[str, Any]] | None = None
        try:
            resp = await self.client.post(
                _WEIGHT_PATH,
                {"pageSize": 200, "modifiedTime": 0, "order": 1},
            )
            if isinstance(resp, list):
                rows = resp
        except OppoHealthError as err:
            _LOGGER.debug("v5 体重接口不可用，回退 v1: %s", err)
        if not rows:
            resp = await self.client.post(_WEIGHT_LEGACY_PATH, {})
            if isinstance(resp, list):
                rows = resp
        if not rows:
            return None

        def _ts(r: dict[str, Any]) -> float:
            return float(r.get("measurementTime") or r.get("modifiedTime") or 0)

        rec = max(rows, key=_ts)
        weight = rec.get("weight")
        bmi = rec.get("bmi")
        kg: float | None = None
        if weight not in (None, ""):
            try:
                val = float(weight)
                # v1 返回克，v5 DBWeightBodyFat.weight 为字符串（可能已为 kg）
                kg = round(val / 1000.0 if val > 300 else val, 2)
            except (TypeError, ValueError):
                kg = None
        return {
            "kg": kg,
            "bmi": round(float(bmi), 1) if bmi not in (None, "") else None,
            "time": int(_ts(rec)) or None,
        }

    # ------------------------------------------------------------------ 运动记录
    async def _fetch_sport(self) -> dict[str, Any] | None:
        since = int(time.time() * 1000) - SPORT_LOOKBACK_DAYS * 86400_000
        body = await self.client.post(
            _SPORT_RECORD_VERSION_PATH, {"modifiedTime": since, "queryFlag": 0}
        )
        versions = sorted(int(v) for v in ((body or {}).get("modifiedTime") or []))
        if not versions:
            return None

        records: list[dict[str, Any]] = []
        for version in versions[-8:]:
            resp = await self.client.post(
                _SPORT_RECORD_DATA_PATH,
                {"modifiedTime": version, "encryptKeyEnc": ""},
            )
            for rec in (resp or {}).get("resultList") or []:
                if rec.get("del") in (1, True) or rec.get("display") in (0, False):
                    continue
                records.append(rec)
        if not records:
            return None

        items: list[dict[str, Any]] = []
        for rec in records:
            start = rec.get("startTimestamp")
            if not start:
                continue
            try:
                meta = json.loads(rec.get("metaData") or "{}")
            except (ValueError, TypeError):
                meta = {}
            dur_ms = meta.get("totalTime") or meta.get("trainedDuration") or 0
            dist_m = meta.get("totalDistance") or 0
            cal = meta.get("totalCalories") or meta.get("trainedCalorie") or 0
            items.append(
                {
                    "start": int(start),
                    "sport_type": meta.get("sportType") or rec.get("sportMode"),
                    "duration_min": round(float(dur_ms) / 60000.0, 1) if dur_ms else 0.0,
                    "distance_km": round(float(dist_m) / 1000.0, 2) if dist_m else 0.0,
                    "calories_kcal": round(float(cal) / 1000.0, 1) if cal else 0.0,
                    "steps": meta.get("totalSteps") or 0,
                    "avg_hr": meta.get("avgHeartRate") or None,
                    "max_hr": meta.get("maxHeartRate") or None,
                }
            )
        if not items:
            return None
        items.sort(key=lambda x: x["start"])
        latest = items[-1]

        lt = time.localtime()
        today_start = int(
            time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)) * 1000
        )
        today_items = [i for i in items if i["start"] >= today_start]

        return {
            "start": latest["start"],
            "sport_type": latest["sport_type"],
            "duration_min": latest["duration_min"],
            "distance_km": latest["distance_km"],
            "calories_kcal": latest["calories_kcal"],
            "steps": latest["steps"],
            "avg_hr": latest["avg_hr"],
            "max_hr": latest["max_hr"],
            "today_count": len(today_items),
            "today_minutes": round(sum(i["duration_min"] for i in today_items), 1),
            "recent": [
                {
                    "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(i["start"] / 1000)),
                    "sport_type": i["sport_type"],
                    "duration_min": i["duration_min"],
                    "distance_km": i["distance_km"],
                    "calories_kcal": i["calories_kcal"],
                    "avg_hr": i["avg_hr"],
                }
                for i in items[-SPORT_RECENT_MAX:][::-1]
            ],
        }
