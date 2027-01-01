"""Sensor platform for OPPO Health (OPPO 健康)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import OppoHealthDataUpdateCoordinator


def _ms_to_datetime(ms: Any) -> datetime | None:
    if not ms:
        return None
    try:
        return dt_util.as_local(datetime.fromtimestamp(float(ms) / 1000, tz=timezone.utc))
    except (TypeError, ValueError, OverflowError):
        return None


TD = SensorDeviceClass
SC = SensorStateClass


def _spec(section: str, field: str, name: str, **extra: Any) -> dict[str, Any]:
    return {"section": section, "field": field, "name": name, **extra}


SENSOR_SPECS: tuple[dict[str, Any], ...] = (
    # ---- 步数 / 活动（今日）
    _spec("steps", "steps", "今日步数", unit="步", state_class=SC.TOTAL_INCREASING, icon="mdi:walk"),
    _spec("steps", "distance_km", "今日距离", unit="km", device_class=TD.DISTANCE,
          state_class=SC.TOTAL_INCREASING, icon="mdi:map-marker-distance"),
    _spec("steps", "calories_kcal", "今日活动热量", unit="kcal", state_class=SC.TOTAL_INCREASING,
          icon="mdi:fire"),
    _spec("steps", "active_minutes", "今日活动时长", unit="min", device_class=TD.DURATION,
          state_class=SC.TOTAL_INCREASING, icon="mdi:timer-sand"),
    _spec("steps", "workout_minutes", "今日锻炼时长", unit="min", device_class=TD.DURATION,
          state_class=SC.TOTAL_INCREASING, icon="mdi:timer"),
    _spec("steps", "move_times", "今日活动次数", state_class=SC.TOTAL_INCREASING,
          icon="mdi:foot-print"),
    _spec("steps", "calories_goal", "今日活动消耗目标", unit="kcal", icon="mdi:fire"),
    _spec("steps", "goal", "今日步数目标", unit="步", icon="mdi:target"),
    # ---- 睡眠（最近一晚）
    _spec("sleep", "total_min", "昨晚睡眠时长", unit="min", device_class=TD.DURATION,
          state_class=SC.MEASUREMENT, icon="mdi:bed"),
    _spec("sleep", "deep_min", "深睡时长", unit="min", device_class=TD.DURATION,
          state_class=SC.MEASUREMENT, icon="mdi:bed"),
    _spec("sleep", "light_min", "浅睡时长", unit="min", device_class=TD.DURATION,
          state_class=SC.MEASUREMENT, icon="mdi:bed"),
    _spec("sleep", "rem_min", "快速眼动时长", unit="min", device_class=TD.DURATION,
          state_class=SC.MEASUREMENT, icon="mdi:bed"),
    _spec("sleep", "wake_min", "睡眠中清醒时长", unit="min", device_class=TD.DURATION,
          state_class=SC.MEASUREMENT, icon="mdi:bed"),
    _spec("sleep", "score", "睡眠得分", state_class=SC.MEASUREMENT, icon="mdi:star-circle"),
    _spec("sleep", "sleep_in", "入睡时间", device_class=TD.TIMESTAMP, format=_ms_to_datetime,
          icon="mdi:bed-clock"),
    _spec("sleep", "sleep_out", "起床时间", device_class=TD.TIMESTAMP, format=_ms_to_datetime,
          icon="mdi:bed-clock"),
    # ---- 心率（最近一天）
    _spec("heart_rate", "avg", "日均心率", unit="bpm", state_class=SC.MEASUREMENT,
          icon="mdi:heart-pulse"),
    _spec("heart_rate", "rest", "静息心率", unit="bpm", state_class=SC.MEASUREMENT,
          icon="mdi:heart-pulse"),
    _spec("heart_rate", "max", "最高心率", unit="bpm", state_class=SC.MEASUREMENT,
          icon="mdi:heart-pulse"),
    _spec("heart_rate", "min", "最低心率", unit="bpm", state_class=SC.MEASUREMENT,
          icon="mdi:heart-pulse"),
    # App 首页心率来自明细表最新一条采样，而不是日统计均值
    _spec("heart_rate_live", "bpm", "最新心率", unit="bpm", state_class=SC.MEASUREMENT,
          icon="mdi:heart-pulse"),
    # ---- 血氧（最近一天）
    _spec("blood_oxygen", "avg", "平均血氧", unit="%", state_class=SC.MEASUREMENT,
          icon="mdi:water-percent"),
    _spec("blood_oxygen", "min", "最低血氧", unit="%", state_class=SC.MEASUREMENT,
          icon="mdi:water-percent"),
    _spec("blood_oxygen", "max", "最高血氧", unit="%", state_class=SC.MEASUREMENT,
          icon="mdi:water-percent"),
    _spec("blood_oxygen_live", "spo2", "最新血氧", unit="%", state_class=SC.MEASUREMENT,
          icon="mdi:water-percent"),
    # ---- 压力（最近一天）
    _spec("stress", "avg", "压力指数", state_class=SC.MEASUREMENT, icon="mdi:emoticon-outline"),
    _spec("stress", "max", "最高压力", state_class=SC.MEASUREMENT, icon="mdi:emoticon-outline"),
    _spec("stress_live", "stress", "最新压力", state_class=SC.MEASUREMENT,
          icon="mdi:emoticon-outline"),
    # ---- 体重
    _spec("weight", "kg", "体重", unit="kg", device_class=TD.WEIGHT, state_class=SC.MEASUREMENT,
          icon="mdi:scale-bathroom"),
    _spec("weight", "bmi", "BMI", state_class=SC.MEASUREMENT, icon="mdi:human-male-height"),
    # ---- 运动记录（最近一次 + 今日汇总）
    _spec("sport", "start", "最近运动时间", device_class=TD.TIMESTAMP, format=_ms_to_datetime,
          icon="mdi:run"),
    _spec("sport", "duration_min", "最近运动时长", unit="min", device_class=TD.DURATION,
          icon="mdi:timer"),
    _spec("sport", "distance_km", "最近运动距离", unit="km", device_class=TD.DISTANCE,
          icon="mdi:map-marker-distance"),
    _spec("sport", "calories_kcal", "最近运动热量", unit="kcal", icon="mdi:fire"),
    _spec("sport", "avg_hr", "最近运动平均心率", unit="bpm", icon="mdi:heart-pulse"),
    _spec("sport", "today_count", "今日运动次数", icon="mdi:run"),
    _spec("sport", "today_minutes", "今日运动时长", unit="min", device_class=TD.DURATION,
          icon="mdi:timer-sand"),
    # ---- 登录凭证
    _spec("account", "days_left", "登录凭证剩余有效期", unit="天", state_class=SC.MEASUREMENT,
          icon="mdi:key-clock"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: OppoHealthDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        OppoHealthSensor(coordinator, entry, spec) for spec in SENSOR_SPECS
    )


class OppoHealthSensor(CoordinatorEntity[OppoHealthDataUpdateCoordinator], SensorEntity):
    """OPPO 健康云端数据传感器。"""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: OppoHealthDataUpdateCoordinator,
        entry: ConfigEntry,
        spec: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._spec = spec
        self._attr_name = spec["name"]
        self._attr_unique_id = f"{DOMAIN}_{entry.unique_id or entry.entry_id}_{spec['section']}_{spec['field']}"
        if spec.get("unit"):
            self._attr_native_unit_of_measurement = spec["unit"]
        if spec.get("device_class"):
            self._attr_device_class = spec["device_class"]
        if spec.get("state_class"):
            self._attr_state_class = spec["state_class"]
        if spec.get("icon"):
            self._attr_icon = spec["icon"]
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.unique_id or entry.entry_id)},
            "name": "OPPO 健康 v2",
            "manufacturer": "OPPO",
            "model": "HeyTap Health 6.13.4 云端",
        }

    @property
    def _section(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self._spec["section"]) or {}

    @property
    def native_value(self):
        section = self._section
        value = section.get(self._spec["field"])
        if value is None:
            return None
        fmt: Callable[[Any], Any] | None = self._spec.get("format")
        return fmt(value) if fmt else value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        section = self._section
        attrs: dict[str, Any] = {}
        date = section.get("date")
        if date is not None:
            attrs["数据日期"] = str(date)
        if section.get("time"):
            attrs["测量时间"] = _ms_to_datetime(section["time"])
        if self._spec["section"] == "steps":
            attrs["步数目标"] = section.get("goal")
        if (
            self._spec["section"] == "sleep"
            and self._spec["field"] == "score"
            and section.get("score_date") is not None
        ):
            attrs["得分日期"] = str(section.get("score_date"))
        if self._spec["section"] == "account":
            if section.get("exp"):
                attrs["到期时间"] = _ms_to_datetime(section.get("exp"))
            if section.get("refresh_exp"):
                attrs["刷新凭证到期时间"] = _ms_to_datetime(section.get("refresh_exp"))
            if section.get("auto_refresh") is not None:
                attrs["自动续期"] = bool(section.get("auto_refresh"))
        if self._spec["section"] == "sport":
            attrs["运动类型"] = section.get("sport_type")
            if self._spec["field"] == "start":
                attrs["最近运动记录"] = section.get("recent")
                attrs["步数"] = section.get("steps")
        return attrs
