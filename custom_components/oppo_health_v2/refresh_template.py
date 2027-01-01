"""欢太账号 open SDK Token 刷新请求的固定模板。

由 OPPO 健康 4.20.36（Android）客户端真实请求抓包固化（2026-12-31），
包含设备/渠道固定头、envInfo 模板与 DeviceSecurityHeader 常量。
一般无需修改本文件。
"""

from __future__ import annotations

REFRESH_HOST = "uc-client-cn.heytapmobi.com"
REFRESH_PATH = "/api/token/refresh"

# 欢太 open SDK（com.oplus.account.open.sdk）内置 RSA 公钥，用于加密一次性 AES 密钥
RSA_PUB_B64 = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDpgSW5VkZ6/xvh+wMXezrOokNdiupuvuMj4RVJy44byWDupl4H37z907A26RVd"
    "FzMeyLUQB4rsDIaXdxCODlljWW+/K96uF5MsDtOFUBw7VlOclIjcYTv/YDQEul8JoXoOuy1Yf3b5sbTpTuVTcl97tAuLJ8PoGe2K7"
    "N3B1eUQqQIDAQAB"
)

# 业务方 appKey（即 refresh 明文体的 bizk 字段）
BIZK = "07f7a77f28c14f70ac927d1dcfac85b3"
# bizk 签名密钥（AcOpenBaseBizkRequestBean.BIZK_SECRET）
BIZK_SIGN_KEY = "6CyfIPKEDKF0RIR3fdtFsQ=="

# DeviceSecurityHeader 明文（设备无 imei/mac 等权限时的固定值）
SEC_HEADER = '{"imei":"","imei1":"","mac":"","serialNum":"","serial":"","wifissid":"","hasPermission":false,"deviceName":"","marketName":""}'

# envInfo 模板（bizAppId=30129205 / bizAppKey / bizPkgName / bizPkgNameSign / deviceId / envParam）
ENV_INFO = '{"bizAppId":"30129205","bizAppKey":"07f7a77f28c14f70ac927d1dcfac85b3","bizPkgName":"com.heytap.health","bizPkgNameSign":"3a2e611a68a673bca131424d8705673e","deviceId":"2fSvfX0HOA2wPVPZ2sh66GuGJu/bM1rV6laPtP/dLnWORqXfUOfGSKukJOzpibSASXsMkfogLbR211HcKMqlyg==","envParam":"%7B%22SysInfo%22%3A%7B%22osVersion%22%3A%22G9650ZHU2ARC6%22%2C%22romVersion%22%3A%22PQ3B.190801.12161200+release-keys%22%2C%22apiVersion%22%3A28%2C%22secVersion%22%3A%222019-07-05%22%2C%22bootloaderVersion%22%3A%22unknown%22%2C%22usbStatus%22%3Afalse%2C%22curTime%22%3A1798705013003%2C%22upTime%22%3A15194003%2C%22activeTime%22%3A15194003%7D%2C%22DevInfo%22%3A%7B%22buildID%22%3A%22%22%2C%22model%22%3A%2225060RK16C%22%2C%22product%22%3A%2225060RK16C%22%2C%22brand%22%3A%22REDMI%22%2C%22hwName%22%3A%22qcom%22%2C%22platform%22%3A%22phone%22%7D%2C%22NetInfo%22%3A%7B%22networkType%22%3A%22%22%2C%22cellIP%22%3A%22%22%2C%22isVpn%22%3Afalse%2C%22vpnIP%22%3A%22%22%7D%2C%22EnvInfo%22%3A%7B%22isRoot%22%3Atrue%2C%22isVirtual%22%3Afalse%2C%22vmApp%22%3A%22%22%2C%22hookFrame%22%3Afalse%2C%22hookMethods%22%3Afalse%2C%22isFileExist%22%3Afalse%2C%22OSisDebuggable%22%3Afalse%2C%22roSecure%22%3A1%7D%2C%22HardInfo%22%3A%7B%22screenSize%22%3A%221920%2C1080%22%2C%22screenDpi%22%3A280%2C%22cpuID%22%3A%22fp+asimd+evtstrm+aes+pmull+sha1+sha2+crc32%2CAArch64+Processor+rev+4+%28aarch64%29%2C8%2CQualcomm+Technologies%2C+Inc+MSM8998%2Cnull%22%2C%22cpuType%22%3A%22x86_64%2Cx86%2Carm64-v8a%2Carmeabi-v7a%2Carmeabi%22%2C%22btName%22%3A%2225060RK16C%22%2C%22btMac%22%3A%22ERR%22%7D%2C%22OtherInfo%22%3A%7B%22batteryStatus%22%3A%22charging%22%2C%22batteryPresent%22%3Atrue%2C%22batteryHealth%22%3A2%2C%22sdkVersion%22%3A%221.1.0%22%7D%7D"}'

# 静态请求头（每次请求随机生成的信封头 X-I-V / X-Key / X-Security / X-Safety / X-Protocol 不在其中）
STATIC_HEADERS: tuple[tuple[str, str], ...] = (
    ('X-BusinessSystem', 'other'),
    ('Ext-Mobile', '//2fSvfX0HOA2wPVPZ2sh66GuGJu/bM1rV6laPtP/dLnWORqXfUOfGSKukJOzpibSASXsMkfogLbR211HcKMqlyg==/1/CN'),
    ('X-Client-Timezone', 'Asia/Shanghai'),
    ('X-System', 'eyJ1aWQiOiIwIiwidXNuIjoiIiwidXR5cGUiOiJQIiwicnBuYW1lIjoiMjUwNjBSSzE2QyIsInJvdGF2ZXIiOiIifQ=='),
    ('X-Client-Device', '2fSvfX0HOA2wPVPZ2sh66GuGJu/bM1rV6laPtP/dLnWORqXfUOfGSKukJOzpibSASXsMkfogLbR211HcKMqlyg=='),
    ('X-SDK', '%7B%22sdkName%22%3A%22UCBasic%22%2C%22sdkBuildTime%22%3A%222024-01-16+14%3A58%3A22%22%2C%22sdkVersionName%22%3A%222.0.8%22%2C%22headerRevisedVersion%22%3A1%7D'),
    ('X-Client-GUID', 'com.heytap.health7bbbd8c366904c1ba4055b3acf7d06ff'),
    ('X-Client-HTOSVersion', '0'),
    ('X-Context', '%7B%22country%22%3A%22CN%22%2C%22maskRegion%22%3A%22CN%22%2C%22timeZone%22%3A%22Asia%5C%2FShanghai%22%2C%22locale%22%3A%22zh_CN%22%7D'),
    ('X-Client-package', 'com.oplus.account.open.sdk'),
    ('X-Sys', '%7B%22romVersion%22%3A%22%22%2C%22osVersion%22%3A%229%22%2C%22androidVersion%22%3A%2228%22%2C%22osVersionCode%22%3A0%2C%22osBuildTime%22%3A1797393601000%2C%22uid%22%3A%220%22%2C%22usn%22%3A%22%22%2C%22utype%22%3A%22P%22%2C%22betaEnv%22%3Afalse%2C%22rpname%22%3A%2225060RK16C%22%2C%22rotaver%22%3A%22%22%2C%22auid%22%3A%22%22%2C%22ouid%22%3A%22%22%2C%22duid%22%3A%22%22%2C%22guid%22%3A%22com.heytap.health7bbbd8c366904c1ba4055b3acf7d06ff%22%2C%22apid%22%3A%22%22%7D'),
    ('X-BIZ-PACKAGE', 'com.heytap.health'),
    ('X-From-HT', 'true'),
    ('X-SDK-VERSION', '1.1.0'),
    ('X-APP', '%7B%22ucVersion%22%3A0%2C%22ucPackage%22%3A%22%22%2C%22acVersion%22%3A101000%2C%22acPackage%22%3A%22com.oplus.account.open.sdk%22%2C%22payVersion%22%3A0%2C%22appPackage%22%3A%22com.heytap.health%22%2C%22deviceId%22%3A%222fSvfX0HOA2wPVPZ2sh66GuGJu%5C%2FbM1rV6laPtP%5C%2FdLnWORqXfUOfGSKukJOzpibSASXsMkfogLbR211HcKMqlyg%3D%3D%22%2C%22appVersion%22%3A4203600%2C%22instantVersion%22%3A%22%22%2C%22hostPackage%22%3A%22com.heytap.health%22%2C%22hostVersion%22%3A4203600%2C%22fromHT%22%3A%22true%22%2C%22overseaClient%22%3A%22false%22%2C%22foldMode%22%3A%22%22%7D'),
    ('X-Op-Upgrade', 'true'),
    ('accept-language', 'zh-CN'),
    ('X-Device', 'eyJ3ZCI6MTkyMCwiaHQiOjEwODAsImRldmljZXR5cGUiOiJwYWQifQ=='),
    ('X-Client-Locale', 'zh_CN'),
    ('X-SDK-TYPE', 'open'),
    ('X-Device-Info', '%7B%22model%22%3A%2225060RK16C%22%2C%22ht%22%3A1080%2C%22wd%22%3A1920%2C%22brand%22%3A%22REDMI%22%2C%22hardwareType%22%3A%22pad%22%2C%22nfc%22%3Atrue%2C%22lsd%22%3Afalse%7D'),
    ('X-BIZ-VERSION', '4.20.36_3209f92_250221'),
    ('Ext-System', '25060RK16C/9/2/REDMI///101000/'),
    ('X-Client-Country', 'CN'),
    ('Ext-App', '/4203600/com.heytap.health'),
    ('X-Protocol-Ver', '3.0'),
    ('X-Protocol-Version', '3.0'),
)
