"""Constants for the OPPO Health (OPPO 健康) integration."""

DOMAIN = "oppo_health_v2"

CONF_TOKEN = "token"
CONF_DEVICE_ID = "device_id"
CONF_SCAN_INTERVAL = "scan_interval"

# 自动续期相关（来自欢太 open SDK 刷新接口返回值）
CONF_REFRESH_TOKEN = "refresh_token"
CONF_SSOID = "ssoid"
CONF_TOKEN_EXP = "token_exp"  # 毫秒时间戳
CONF_REFRESH_TOKEN_EXP = "refresh_token_exp"  # 毫秒时间戳

DEFAULT_SCAN_INTERVAL = 1800  # 兼容旧选项字段，现调度不再使用固定值
# 全量数据（睡眠/心率/血氧/压力/体重/运动）随机间隔：21～42 分钟
RANDOM_SCAN_INTERVAL_MIN = 21 * 60
RANDOM_SCAN_INTERVAL_MAX = 42 * 60
# 轻量步数刷新随机间隔：4～7 分钟，保证今日步数至少和旧版一样及时
STEPS_SCAN_INTERVAL_MIN = 4 * 60
STEPS_SCAN_INTERVAL_MAX = 7 * 60
MIN_SCAN_INTERVAL = 120
MAX_SCAN_INTERVAL = 7200

# 版本列表回看窗口（天）：轮询时只拉最近 N 天的版本变更
LOOKBACK_DAYS = 3

# access token 到期前提前多久自动刷新（毫秒），与 SDK accessTokenRfAdv（5 天）一致
TOKEN_REFRESH_AHEAD_MS = 5 * 86400_000
# refresh token 到期前多久就认为无法再刷新，只能重新登录（SDK refreshTokenRfAdv = 3600 秒）
REFRESH_TOKEN_AHEAD_MS = 3600_000
# 刷新成功后服务端未换发新 token / 刷新失败时的重试间隔（毫秒）
REFRESH_RETRY_INTERVAL_MS = 6 * 3600_000
