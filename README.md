# ha-oppohealth-v2

OPPO 健康 v2：按 OPPO 健康新版 App **6.13.4**（versionCode 6130400，`com.heytap.health`）的接口重新实现的新版 Home Assistant 自定义集成。旧版 `ha-oppohealth`（`oppo_health` 域）保留不动，可并行运行。

## 与旧版的主要差异

- 请求头使用新版 App 标识：`appVersion=6130400`、`versionName=6.13.4_39b2b02_261224`、`app-key-version=1732499446015`；签名复用服务端仍接受的旧 HMAC 兼容通道。
- 数据接口采用新版 App 的 v5 接口：心率/压力/血氧的日统计（StatVersionList + pullStatVersionPageData）与最新采样明细（DetailVersionList + query*DetailData），睡眠日统计与得分，步数/目标，以及运动记录。
- 体重：优先调用新版 `v5/c2s/health/weight/queryUserWeight`（`pageSize/modifiedTime/order` 分页体）；若云端该接口拒绝兼容签名，自动回退 `v1/c2s/health/weight/queryUserWeight`，保证体重/BMI 仍可用。
- 独立域名 `oppo_health_v2`、独立设备与实体（`OPPO 健康 v2`），不会覆盖旧版 `oppo_health` 的任何实体。
- 配置流程支持「从旧版 OPPO 健康导入凭证」，无需重新抓包。

## 登录与凭证

沿用 ACCESS_ token + refresh_token + ssoid 自动续期；新版 App 的账号刷新改走用户中心组件，旧刷新接口目前仍可用，后续若失效需要重新抓取新版 token。

## 实体

与旧版相同口径：今日步数/距离/活动热量/活动时长/锻炼时长/活动次数/步数目标/消耗目标，睡眠时长与得分、入睡起床时间，日均/静息/最高/最低心率、最新心率，平均/最低/最高血氧、最新血氧，压力指数/最高压力/最新压力，体重/BMI，最近运动与今日运动汇总，登录凭证剩余有效期。

默认每 30 分钟轮询一次，可在集成选项中调整。
