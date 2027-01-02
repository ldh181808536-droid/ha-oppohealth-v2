# ha-oppohealth-v2

OPPO 健康 v2：按 OPPO 健康新版 App **6.13.4**（versionCode 6130400，`com.heytap.health`）的接口重新实现的新版 Home Assistant 自定义集成。旧版 `ha-oppohealth`（`oppo_health` 域）保留不动，可并行运行。

## 与旧版的主要差异

- 请求头使用新版 App 标识：`appVersion=6130400`、`versionName=6.13.4_39b2b02_261224`、`app-key-version=1732499446015`；签名复用服务端仍接受的旧 HMAC 兼容通道。
- 数据接口采用新版 App 的 v5 接口：心率/压力/血氧的日统计（StatVersionList + pullStatVersionPageData）与最新采样明细（DetailVersionList + query*DetailData），睡眠日统计与得分，步数/目标，以及运动记录。
- 体重：优先调用新版 `v5/c2s/health/weight/queryUserWeight`（`pageSize/modifiedTime/order` 分页体）；若云端该接口拒绝兼容签名，自动回退 `v1/c2s/health/weight/queryUserWeight`，保证体重/BMI 仍可用。
- 独立域名 `oppo_health_v2`、独立设备与实体（`OPPO 健康 v2`），不会覆盖旧版 `oppo_health` 的任何实体。
- 配置流程支持「从旧版 OPPO 健康导入凭证」，无需重新抓包。

## 登录与凭证

token 自动续期已适配 OPPO 健康 6.13.4 新版账号 SDK：优先调用 `POST https://client-uc.heytapmobi.com/authorization/v1/token/refresh`（`envInfo` + `HMAC1_SK` 请求签名 + `V1` 信封：RSA-OAEP-SHA1 包裹一次性 AES-256-CTR 密钥），不再依赖新版 App 已移除的旧版 open SDK 刷新通道；若新版刷新失败且凭证带 `ssoid`，自动回退旧版 `uc-client-cn.heytapmobi.com/api/token/refresh` 作为兼容兜底。配置流程支持「从旧版 OPPO 健康导入凭证」，无需重新抓包。

## 实体

与旧版相同口径：今日步数/距离/活动热量/活动时长/锻炼时长/活动次数/步数目标/消耗目标，睡眠时长与得分、入睡起床时间，日均/静息/最高/最低心率、最新心率，平均/最低/最高血氧、最新血氧，压力指数/最高压力/最新压力，体重/BMI，最近运动与今日运动汇总，登录凭证剩余有效期。

数据刷新对齐 OPPO 健康 App 的正常同步节奏：**所有数据统一每 30～60 分钟随机全量刷新一次**，不再做 4～7 分钟的分钟级高频步数轮询；每次完成后重新随机抽取下一次间隔。手动刷新会调用 `oppo_health_v2.refresh_now` 立即全量刷新 v2，并触发旧版 OPPO 健康立即刷新，不再重载集成。
