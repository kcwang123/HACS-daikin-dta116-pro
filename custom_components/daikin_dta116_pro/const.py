"""Constants for the Daikin DTA116 Modbus integration."""

from homeassistant.components.climate.const import (
    FAN_AUTO, SWING_ON
)

# DEBUG 設定 (改由 configuration.yaml 控制，不再硬編於此)
CONF_DEBUG_ENABLED = "debug_enabled"
CONF_DEBUG_UNIT_IDS = "debug_unit_ids"
DOMAIN = "daikin_dta116_pro"
CONF_GATEWAYS = "gateways"
CONF_HOST = "host"
CONF_PORT = "port"
CONF_NAME = "name"
DEFAULT_PORT = 502


def gateway_key(host, port):
    """網關唯一鍵 (host:port)，用於 config entry unique_id 與 Device 識別符。"""
    return f"{host}:{port}"

# 通訊參數
INTER_COMMAND_DELAY = 0.1
CONST_MAX_BATCH_READ_SIZE = 32
# 命令合併視窗 (trailing-edge debounce)：連續操作同一台內機時，每個新命令
# 都重置此計時器，視窗結束後只寫入「最後一個值」。期間 UI 立即樂觀更新。
WRITE_COALESCE_INTERVAL = 3.0
ADDR_IN_CONN_STATUS_BASE = 2000

# 31001 能力位元 (具名常數，提高可讀性)
CAP_FAN_ONLY = 1 << 0
CAP_COOL = 1 << 1
CAP_HEAT = 1 << 2
CAP_AUTO = 1 << 3
CAP_DRY = 1 << 4
CAP_SWING_AUTO = 1 << 7
CAP_SWING_SETTING = 1 << 11
CAP_FAN_ADJUSTABLE = 1 << 15

# [Spec] 風速定義: 0:Auto, 1-5:Levels
FAN_LEVEL_1 = "Level 1"
FAN_LEVEL_2 = "Level 2"
FAN_LEVEL_3 = "Level 3"
FAN_LEVEL_4 = "Level 4"
FAN_LEVEL_5 = "Level 5"

HA_FAN_TO_DAIKIN = {
    FAN_AUTO: 0,
    FAN_LEVEL_1: 1,
    FAN_LEVEL_2: 2,
    FAN_LEVEL_3: 3,
    FAN_LEVEL_4: 4,
    FAN_LEVEL_5: 5
}

# [Spec] 風向定義
SWING_POS_1 = "Pos 1"
SWING_POS_2 = "Pos 2"
SWING_POS_3 = "Pos 3"
SWING_POS_4 = "Pos 4"
SWING_POS_5 = "Pos 5"
SWING_STOP = "Stop"

HA_SWING_TO_DAIKIN = {
    SWING_POS_1: 0,
    SWING_POS_2: 1,
    SWING_POS_3: 2,
    SWING_POS_4: 3,
    SWING_POS_5: 4,
    SWING_STOP: 6,
    SWING_ON: 7
}

# 反向對照 (狀態讀取用)
DAIKIN_TO_HA_SWING = {v: k for k, v in HA_SWING_TO_DAIKIN.items()}

# 模式對應表 (大金 Modbus: 7=除濕)
DAIKIN_TO_HA_STATE = {0: "fan_only", 1: "heat", 2: "cool", 3: "auto", 7: "dry"}
HA_STATE_TO_DAIKIN = {"fan_only": 0, "heat": 1, "cool": 2, "auto": 3, "dry": 7, "off": 0}