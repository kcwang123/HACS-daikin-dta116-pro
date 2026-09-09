"""Daikin DTA116 Pro Climate Platform."""
import logging
import asyncio
import time
from datetime import timedelta
from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature
from homeassistant.const import UnitOfTemperature, ATTR_TEMPERATURE, PRECISION_TENTHS
from homeassistant.components.climate.const import HVACMode, FAN_AUTO, SWING_ON
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_call_later

from .const import (
    DAIKIN_TO_HA_STATE, HA_STATE_TO_DAIKIN,
    HA_SWING_TO_DAIKIN, DAIKIN_TO_HA_SWING,
    SWING_POS_1, SWING_POS_2, SWING_POS_3, SWING_POS_4, SWING_POS_5, SWING_STOP,
    CAP_FAN_ONLY, CAP_COOL, CAP_HEAT, CAP_AUTO, CAP_DRY,
    CAP_SWING_AUTO, CAP_SWING_SETTING, CAP_FAN_ADJUSTABLE,
    DOMAIN, WRITE_COALESCE_INTERVAL,
)
from .register_map import parse_unit_id, ctrl_addr, status_addr, comm_status_index, caps_addr

# 依手冊風量段數定義，動態產生每台內機的風速選項與 raw 對照
# 段數(steps) = (caps >> 12) & 0x07 ; raw 值依手冊 4-2-2 風量段數表
SEGMENT_FAN = {
    0: [(FAN_AUTO, 0)],
    1: [(FAN_AUTO, 0), ("High", 6)],
    2: [(FAN_AUTO, 0), ("Low", 1), ("High", 6)],
    3: [(FAN_AUTO, 0), ("Low", 1), ("Med", 3), ("High", 6)],
    4: [(FAN_AUTO, 0), ("Low", 1), ("Med", 2), ("High", 3)],
    5: [(FAN_AUTO, 0), ("LL", 1), ("L", 2), ("M", 3), ("H", 4), ("HH", 5)],
}

# 異常代碼值 → 字母 (手冊 5. 異常代碼映射表)
_ERROR_LETTER = {
    0: "0", 1: "A", 2: "C", 3: "E", 4: "H", 5: "F", 6: "J", 7: "L", 8: "P", 9: "U",
    10: "9", 11: "8", 12: "7", 13: "6", 14: "5", 15: "4", 16: "3", 17: "2", 18: "1",
    19: "G", 20: "K", 21: "M", 22: "N", 23: "R", 24: "T", 25: "V", 26: "W", 27: "X",
    28: "Y", 29: "Z", 30: "*", 31: "",
}

_LOGGER = logging.getLogger(__name__)

# 透過 Proxy 建議維持在 15-30 秒之間以降低總線壓力
SCAN_INTERVAL = timedelta(seconds=15)

# 寫入後樂觀狀態保留秒數：這段期間輪詢跳過狀態讀取，
# 之後的下一次輪詢直接以實機狀態為準（面板變更一律優先，不重送）。
JUST_WROTE_SKIP = 5

# 32001 鏡像落後保護：DIII-NET 把實際狀態同步回 32001 可能落後數十秒
# (實測 4F/1-03 約 52 秒)，寫入成功後這段時間內，輪詢若只讀到「寫入前的舊值」
# 則不沖掉 UI 的樂觀狀態；讀到任何「既非舊值也非目標值」的狀態
# （=面板/外部變更）則立即接受。
MIRROR_LAG_HOLD = 90

# 連續讀取失敗達此次數才標 unavailable（約 5 * 15s = 75s）
FAIL_THRESHOLD = 5


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up Daikin AC entities from a config entry (background discovery)."""
    gateway = hass.data[DOMAIN]["entry_gw"].get(entry.entry_id)
    if gateway is None:
        return False

    async def _discover():
        # 若 entry 已在探索完成前被卸載（reload），不再加入實體
        if entry.entry_id not in hass.data[DOMAIN]["entry_gw"]:
            return
        units = await gateway.discover_units()
        if entry.entry_id not in hass.data[DOMAIN]["entry_gw"]:
            return
        if units:
            new_entities = [DaikinProAC(gateway, u) for u in units]
            async_add_entities(new_entities)
            hass.data[DOMAIN]["entities"].setdefault(entry.entry_id, []).extend(new_entities)
            _LOGGER.info("%s discovered %s units.", gateway.name, len(units))
        else:
            _LOGGER.warning("Gateway '%s' responded but no units were discovered.", gateway.name)

    # 背景探索：避免 HA 啟動被網關連線卡住；task 存起來供 unload 取消
    task = hass.async_create_task(_discover())
    hass.data[DOMAIN].setdefault("tasks", {})[entry.entry_id] = task
    return True


class DaikinProAC(ClimateEntity):
    """Daikin AC Entity via DTA116 Modbus Gateway."""
    _attr_has_entity_name = True
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = PRECISION_TENTHS
    _attr_target_temperature_step = 0.5

    def __init__(self, gateway, unit_data):
        self._gateway = gateway
        self._unit_id = unit_data["id"]
        self._caps = unit_data.get("capabilities", 0xFFFF)

        g_idx, u_idx = parse_unit_id(self._unit_id)
        self._g_idx = g_idx
        self._u_idx = u_idx

        # 讀取與寫入地址偏移計算
        self._addr_read = status_addr(g_idx, u_idx)
        self._addr_write_base = ctrl_addr(g_idx, u_idx)

        self._attr_unique_id = f"{gateway.name}_{self._unit_id}".replace(" ", "_")
        self._attr_name = f"{gateway.name} {self._unit_id}"
        self._log_prefix = f"[{gateway.name}] [{self._unit_id}]"

        self._attr_hvac_mode = HVACMode.OFF
        self._attr_fan_mode = FAN_AUTO
        self._attr_swing_mode = SWING_STOP
        self._attr_target_temperature = 25.0
        self._attr_min_temp = 16.0
        self._attr_max_temp = 30.0
        self._last_write_time = 0
        self._attr_available = True
        # 可用性失敗計數
        self._fail_count = 0
        # 命令合併 (trailing-edge debounce)：連續操作只送最後一個值
        self._pending_overlay = None       # {hvac_mode/fan_mode/swing_mode/temp: 值}
        self._cancel_write_timer = None    # async_call_later 的取消 handle
        # 鏡像落後保護：寫入成功後等待 32001 追上的顯示保持
        self._expected = None              # (mode, fan, swing, temp) 最後成功寫入的目標
        self._pre_write = None             # 寫入前的實機狀態（用於辨識外部變更）
        self._expected_deadline = 0
        # 記住最後一次非 OFF 模式（async_turn_on 使用）
        self._last_mode = HVACMode.COOL

        # 額外監控參數 (手冊 32001~32006，透過 extra_state_attributes 暴露)
        self._attr_force_stop = False
        self._attr_filter_status = 0
        self._attr_outdoor_mode = None
        self._attr_cool_heat_authority = None
        self._attr_fault = False
        self._attr_warning = False
        self._attr_error_code = ""
        self._attr_temp_sensor_error = False

        # F5: 溫度上下限 (31002/31003)
        caps_full = unit_data.get("caps_full")
        if caps_full and len(caps_full) >= 3:
            self._init_temp_limits(caps_full)

        self._init_features()

    @property
    def device_info(self):
        """將內機掛載到所屬網關 Device 之下。
        Device 識別符用 gateway.unique_key (host:port) 保證唯一，
        即使兩台網關被取了同名也不會合併；entity unique_id 仍用 name_unit 以保留舊設定。"""
        return DeviceInfo(
            identifiers={(DOMAIN, self._gateway.unique_key)},
            name=self._gateway.name,
            manufacturer="Daikin",
            model="DTA116A621 Modbus Gateway",
        )

    def _init_temp_limits(self, caps_full):
        """解析 31002/31003 的製冷/製熱溫度上下限 (F5)"""
        try:
            cool_hi = self._to_signed(caps_full[1] & 0xFF, bits=8)
            cool_lo = self._to_signed((caps_full[1] >> 8) & 0xFF, bits=8)
            heat_hi = self._to_signed(caps_full[2] & 0xFF, bits=8)
            heat_lo = self._to_signed((caps_full[2] >> 8) & 0xFF, bits=8)
            self._attr_min_temp = float(min(cool_lo, heat_lo))
            self._attr_max_temp = float(max(cool_hi, heat_hi))
        except Exception:
            self._attr_min_temp = 16.0
            self._attr_max_temp = 30.0

    def _dbg(self, msg, *args):
        """詳細 debug log，依 options 的 debug_unit_ids 陣列鎖定多台"""
        if self._gateway.is_debug_enabled(self._unit_id):
            _LOGGER.info(msg, *args)

    @staticmethod
    def _to_signed(reg, bits=16):
        """將無號暫存器轉為有號整數 (最高位為符號位)。bits 可為 8 或 16。"""
        return reg - (1 << bits) if reg & (1 << (bits - 1)) else reg

    def _set_available(self, value):
        """統一設定 available，僅在狀態翻轉時推送 HA。"""
        if self._attr_available != value:
            self._attr_available = value
            self.async_write_ha_state()

    def _count_read_failure(self):
        """讀取失敗計數 +1；達門檻則標 unavailable。"""
        self._fail_count += 1
        if self._fail_count >= FAIL_THRESHOLD:
            self._set_available(False)

    def _note_read_ok(self):
        """讀取成功：清除失敗計數，若曾 unavailable 則恢復。"""
        self._fail_count = 0
        self._set_available(True)

    def _init_features(self):
        """防禦性功能初始化：確保所有機型都能在 HA UI 正常顯示"""
        # 1. 模式初始化
        self._attr_hvac_modes = [HVACMode.OFF]
        if self._caps & CAP_FAN_ONLY: self._attr_hvac_modes.append(HVACMode.FAN_ONLY)
        if self._caps & CAP_COOL: self._attr_hvac_modes.append(HVACMode.COOL)
        if self._caps & CAP_HEAT: self._attr_hvac_modes.append(HVACMode.HEAT)
        if self._caps & CAP_AUTO: self._attr_hvac_modes.append(HVACMode.AUTO)
        if self._caps & CAP_DRY: self._attr_hvac_modes.append(HVACMode.DRY)

        # 2. 風速初始化 (依段數動態產生，對照手冊風量編碼表)
        fan_adjustable = 1 if self._caps & CAP_FAN_ADJUSTABLE else 0
        steps = (self._caps >> 12) & 0x07
        if not fan_adjustable or steps in (0, 6, 7):
            self._fan_to_daikin = {FAN_AUTO: 0}
            self._daikin_to_fan = {0: FAN_AUTO}
            self._attr_fan_modes = [FAN_AUTO]
        else:
            fan_defs = SEGMENT_FAN.get(steps, SEGMENT_FAN[3])
            self._fan_to_daikin = {lbl: raw for lbl, raw in fan_defs}
            self._daikin_to_fan = {raw: lbl for lbl, raw in fan_defs}
            self._attr_fan_modes = list(self._fan_to_daikin.keys())

        # 3. 擺葉初始化 (bit11=風向設定；bit7=風向自動，決定是否提供 SWING_ON)
        if self._caps & CAP_SWING_SETTING:
            swing_steps = (self._caps >> 8) & 0x07
            self._attr_swing_modes = [SWING_STOP]
            if self._caps & CAP_SWING_AUTO:
                self._attr_swing_modes.append(SWING_ON)
            if swing_steps >= 2: self._attr_swing_modes.extend([SWING_POS_1, SWING_POS_2])
            if swing_steps >= 3: self._attr_swing_modes.append(SWING_POS_3)
            if swing_steps >= 4: self._attr_swing_modes.append(SWING_POS_4)
            if swing_steps >= 5: self._attr_swing_modes.append(SWING_POS_5)
        else:
            self._attr_swing_modes = []

        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE |
            ClimateEntityFeature.FAN_MODE |
            ClimateEntityFeature.TURN_OFF |
            ClimateEntityFeature.TURN_ON
        )
        if self._attr_swing_modes:
            self._attr_supported_features |= ClimateEntityFeature.SWING_MODE

        _LOGGER.info("%s Features Initialized: Steps=%s, FanModes=%s",
                     self._log_prefix, steps, self._attr_fan_modes)

    @property
    def extra_state_attributes(self):
        """暴露手冊額外監控參數，供 HA 開發者工具 / automation 讀取"""
        return {
            "force_stop": self._attr_force_stop,
            "filter_status": self._attr_filter_status,
            "outdoor_mode": self._attr_outdoor_mode,
            "cool_heat_authority": self._attr_cool_heat_authority,
            "fault": self._attr_fault,
            "warning": self._attr_warning,
            "error_code": self._attr_error_code,
            "temp_sensor_error": self._attr_temp_sensor_error,
        }

    async def async_update(self):
        """讀取狀態並進行動態數據校準"""
        # 寫入後 5 秒內只跳過「暫存器讀取」，仍照常評估 available/通訊狀態
        just_wrote = time.time() - self._last_write_time < JUST_WROTE_SKIP

        try:
            # F4: 離線 / 通訊偵測（30006+ 通訊狀態 bit）
            status = await self._gateway.get_gateway_status()
            if status is None:
                self._count_read_failure()
                return

            comm_error = (status[comm_status_index(self._g_idx)] >> self._u_idx) & 0x01
            if comm_error:
                # 該內機通信異常 → 標離線（明確信號，立即處理）
                self._fail_count = 0
                self._set_available(False)
                return

            # 通訊正常 → 確保 available
            self._set_available(True)

            if just_wrote:
                # 剛寫入完，跳過沉重的狀態暫存器讀取（狀態已由寫入結果更新）
                return

            regs = await self._gateway.safe_read_input_registers(address=self._addr_read, count=6)
            if not regs:
                self._count_read_failure()
                return

            # 成功讀到即時狀態
            self._note_read_ok()

            # [L1 DEBUG SWITCH]
            self._dbg("%s [POLL READ] Addr: %s, Raw Regs: %s, Hex: %s",
                      self._log_prefix, self._addr_read, regs, [hex(r) for r in regs])

            reg0 = regs[0]
            is_on = reg0 & 1

            # --- 風速解析與強制校準 (依段數對照表) ---
            f_raw = (reg0 >> 12) & 0x07
            fan_str = self._daikin_to_fan.get(f_raw)
            if not (fan_str and fan_str in self._attr_fan_modes):
                fan_str = self._attr_fan_modes[0]

            # 擺葉狀態解析 (bit11=風向自動, bit8-10=風向位置)
            swing_auto = (reg0 >> 11) & 0x01
            s_raw = (reg0 >> 8) & 0x07
            if swing_auto:
                swing_str = SWING_ON
            else:
                swing_str = DAIKIN_TO_HA_SWING.get(s_raw, SWING_STOP)
            if swing_str not in self._attr_swing_modes:
                swing_str = self._attr_swing_mode

            # 模式、設定溫度、目前溫度 (溫度為有號 16 位)
            d_mode = regs[1] & 0x0F
            mode_str = DAIKIN_TO_HA_STATE.get(d_mode, HVACMode.FAN_ONLY) if is_on else HVACMode.OFF
            target_temp = self._to_signed(regs[2]) / 10.0
            current_temp = self._to_signed(regs[4]) / 10.0

            # --- 鏡像落後保護 (MIRROR_LAG_HOLD)：寫入後 32001 可能落後數十秒 ---
            # (a) 讀到 expected        → 鏡像已追上，正常接受
            # (b) 讀到非 pre_write 值  → 面板/外部變更 → 立即接受 (面板優先)
            # (c) 逾時                → 接受實際值（寫入可能真失敗，交由 warning 判讀）
            # (d) 讀到 pre_write 舊值  → 持續顯示 expected，不讓落後鏡像沖掉 UI
            if self._expected is not None:
                parsed = (mode_str, fan_str, swing_str, round(target_temp, 1))
                if parsed == self._expected:
                    self._expected = None
                elif parsed != self._pre_write:
                    self._expected = None
                elif time.time() > self._expected_deadline:
                    self._expected = None
                    self._dbg("%s [MIRROR LAG] Timeout: mirror never matched, accepting %s",
                              self._log_prefix, parsed)
                else:
                    self._dbg("%s [MIRROR LAG] Holding optimistic %s (mirror still %s)",
                              self._log_prefix, self._expected, parsed)
                    mode_str, fan_str, swing_str, target_temp = self._expected

            self._attr_hvac_mode = mode_str
            self._attr_fan_mode = fan_str
            self._attr_swing_mode = swing_str
            self._attr_target_temperature = target_temp
            self._attr_current_temperature = current_temp

            # --- 額外監控參數 (手冊 32001~32006) ---
            self._attr_force_stop = bool((regs[0] >> 2) & 0x01)
            self._attr_filter_status = (regs[1] >> 4) & 0x0F
            outdoor = (regs[1] >> 8) & 0x0F
            self._attr_outdoor_mode = {0: "fan_only", 1: "heat", 2: "cool"}.get(outdoor)
            self._attr_cool_heat_authority = (regs[1] >> 14) & 0x03
            self._attr_fault = bool((regs[3] >> 9) & 0x01)
            self._attr_warning = bool((regs[3] >> 10) & 0x01)
            code1 = regs[3] & 0x0F
            code2 = (regs[3] >> 4) & 0x1F
            if self._attr_fault or self._attr_warning or code1 or code2:
                self._attr_error_code = _ERROR_LETTER.get(code2, "") + _ERROR_LETTER.get(code1, "")
            else:
                self._attr_error_code = ""
            self._attr_temp_sensor_error = bool((regs[5] >> 8) & 0x01)

        except Exception as e:
            self._count_read_failure()
            _LOGGER.debug("%s Update polling failed (Proxy busy?): %s", self._log_prefix, e)

    # --- 以下控制邏輯 ---
    def _build_packet_ctrl(self, is_on, mode_ha, fan_ha, swing_ha):
        pwr = 1 if is_on else 0
        m_val = HA_STATE_TO_DAIKIN.get(mode_ha, 3)
        f_val = self._fan_to_daikin.get(fan_ha, 0)
        s_val = HA_SWING_TO_DAIKIN.get(swing_ha, 6)
        swing_auto = 1 if swing_ha == SWING_ON else 0

        ctrl_mode_val = m_val if m_val != 0 else 2

        # 依手冊 4-2-2 (42001):
        # bit0=運轉/停止, bit4-7=運轉模式, bit8-10=風向, bit11=風向自動, bit12-14=風量
        return (
            (pwr & 0x01)
            | ((ctrl_mode_val & 0x0F) << 4)
            | ((s_val & 0x07) << 8)
            | ((swing_auto & 0x01) << 11)
            | ((f_val & 0x07) << 12)
        )

    def _build_packet_mode(self, mode_ha):
        # Word1 (42002): bit0-3=設定運轉模式；bit8-11=過濾信號復位(0=不復位)
        m_val = HA_STATE_TO_DAIKIN.get(mode_ha, 3)
        return (m_val & 0x0F)

    # --- 命令合併 (trailing-edge debounce) ---
    def _stage_command(self, overlay):
        """連續操作同一台內機時先合併：每個新命令重置 WRITE_COALESCE_INTERVAL
        計時器，視窗結束後只寫入最後一個值。UI 立即樂觀更新，不等寫入。"""
        if self._pending_overlay is None:
            self._pending_overlay = {}
        self._pending_overlay.update(overlay)

        # 立即樂觀更新被動的欄位（命令尚未寫入實機）
        self._apply_optimistic(overlay)

        # 鎖住輪詢：避免視窗期間輪詢用實機舊值沖掉樂觀狀態
        self._last_write_time = time.time()

        # 重置計時器（trailing edge）
        if self._cancel_write_timer is not None:
            self._cancel_write_timer()
        self._cancel_write_timer = async_call_later(
            self.hass, WRITE_COALESCE_INTERVAL, self._async_flush_write
        )

    def _apply_optimistic(self, overlay):
        """Stage 時立即反映在 HA UI（命令尚未寫入實機）。"""
        mode = overlay.get("hvac_mode")
        if mode is not None:
            self._attr_hvac_mode = mode
            if mode != HVACMode.OFF:
                self._last_mode = mode
                if mode == HVACMode.DRY:
                    self._attr_fan_mode = FAN_AUTO
        if "fan_mode" in overlay:
            self._attr_fan_mode = overlay["fan_mode"]
        if "swing_mode" in overlay:
            self._attr_swing_mode = overlay["swing_mode"]
        if "temp" in overlay:
            self._attr_target_temperature = overlay["temp"]
        self.async_write_ha_state()

    async def _async_flush_write(self, _now=None):
        """合併視窗結束：重讀實機為基準，合併 overlay 後一次寫入。
        只有使用者真的動過的欄位用命令值覆蓋，其餘以實機真值為準
        （面板在視窗內做的變更不會被 HA 快取蓋掉）。"""
        self._cancel_write_timer = None
        overlay = self._pending_overlay or {}
        self._pending_overlay = None
        self._expected = None  # 舊的顯示保持作廢，以本次寫入為準
        if not overlay:
            return

        try:
            actual = await self._read_actual_state()
            if actual is None:
                # 讀不到實機（通訊異常）：退回 HA 快取當基準（行為同舊版），命令不丟
                actual = {
                    "is_on": self._attr_hvac_mode != HVACMode.OFF,
                    "hvac_mode": self._attr_hvac_mode,
                    "fan_mode": self._attr_fan_mode,
                    "swing_mode": self._attr_swing_mode,
                    "temp": self._attr_target_temperature,
                }

            hvac_mode = overlay.get("hvac_mode", actual["hvac_mode"])
            fan_mode = overlay.get("fan_mode", actual["fan_mode"])
            swing_mode = overlay.get("swing_mode", actual["swing_mode"])
            temp_val = overlay.get("temp", actual["temp"])

            ok = await self._write_target(hvac_mode, fan_mode, swing_mode, temp_val, actual)
            if not ok:
                # 寫入失敗：用實機值回滾 UI，不留樂觀假狀態
                _LOGGER.warning("%s Write failed (mode=%s fan=%s swing=%s temp=%s) — UI rolled back",
                                self._log_prefix, hvac_mode, fan_mode, swing_mode, temp_val)
                self._attr_hvac_mode = actual["hvac_mode"]
                self._attr_fan_mode = actual["fan_mode"]
                self._attr_swing_mode = actual["swing_mode"]
                self._attr_target_temperature = actual["temp"]
                self._last_write_time = 0  # 解除輪詢鎖，讓下一次輪詢立即校正
                self.async_write_ha_state()
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("%s Flush write failed: %s", self._log_prefix, err)

    async def _read_actual_state(self):
        """force 讀取 32001-32006 並解析為實機當前狀態；失敗回 None。"""
        regs = await self._gateway.safe_read_input_registers(self._addr_read, 6, force=True)
        if not regs:
            return None
        reg0 = regs[0]
        is_on = bool(reg0 & 0x01)
        mode_ha = DAIKIN_TO_HA_STATE.get(regs[1] & 0x0F, HVACMode.FAN_ONLY) if is_on else HVACMode.OFF
        swing_mode = SWING_ON if (reg0 >> 11) & 0x01 else DAIKIN_TO_HA_SWING.get((reg0 >> 8) & 0x07, SWING_STOP)
        return {
            "is_on": is_on,
            "hvac_mode": mode_ha,
            "fan_mode": self._daikin_to_fan.get((reg0 >> 12) & 0x07, FAN_AUTO),
            "swing_mode": swing_mode,
            "temp": self._to_signed(regs[2]) / 10.0,
        }

    async def _write_target(self, hvac_mode, fan_mode, swing_mode, temp_val, actual):
        """組封包並寫入 42001-42003；JIT baseline 以實機真值對齊。"""
        is_on = hvac_mode != HVACMode.OFF
        target_mode = hvac_mode if is_on else (actual["hvac_mode"] if actual["is_on"] else HVACMode.FAN_ONLY)
        final_fan = FAN_AUTO if target_mode == HVACMode.DRY else fan_mode

        val_ctrl = self._build_packet_ctrl(is_on, target_mode, final_fan, swing_mode)
        val_mode = self._build_packet_mode(target_mode)
        val_temp = int(temp_val * 10) & 0xFFFF
        payload = [val_ctrl, val_mode, val_temp]

        # --- JIT Sync：baseline 來自實機真值，不再是 HA 快取 ---
        curr_mode_ha = actual["hvac_mode"] if actual["is_on"] else HVACMode.FAN_ONLY
        curr_fan = FAN_AUTO if curr_mode_ha == HVACMode.DRY else actual["fan_mode"]
        curr_ctrl = self._build_packet_ctrl(actual["is_on"], curr_mode_ha, curr_fan, actual["swing_mode"])
        curr_payload = [curr_ctrl, self._build_packet_mode(curr_mode_ha), int(actual["temp"] * 10) & 0xFFFF]

        if payload != curr_payload:
            self._dbg("%s [JIT SYNC] Aligning Holding Regs: %s", self._log_prefix, curr_payload)
            await self._gateway.safe_write_registers(self._addr_write_base, curr_payload)
            await asyncio.sleep(0.15)  # 給予 DTA116 處理時間

        self._dbg(
            "%s [WRITE INIT] Addr: %s, Target Payload: %s, Hex: [Ctrl: %s, Mode: %s, Temp: %s]",
            self._log_prefix, self._addr_write_base, payload,
            hex(val_ctrl), hex(val_mode), hex(val_temp)
        )

        # 更新時間鎖定，阻擋後續輪詢直到寫入完成 + JUST_WROTE_SKIP
        self._last_write_time = time.time()
        write_success = await self._gateway.safe_write_registers(self._addr_write_base, payload)

        self._dbg("%s [WRITE RESULT] Success: %s", self._log_prefix, write_success)

        if write_success:
            # 記住最後一次非 OFF 模式（供 async_turn_on 使用）
            if hvac_mode != HVACMode.OFF:
                self._last_mode = hvac_mode

            # 鏡像落後保護：等待 32001 追上目標值；期間讀到寫入前舊值不沖掉 UI
            self._expected = (hvac_mode, final_fan, swing_mode, round(temp_val, 1))
            self._pre_write = (
                actual["hvac_mode"], actual["fan_mode"],
                actual["swing_mode"], round(actual["temp"], 1),
            )
            self._expected_deadline = time.time() + MIRROR_LAG_HOLD

            self._attr_hvac_mode = hvac_mode
            self._attr_fan_mode = final_fan
            self._attr_swing_mode = swing_mode
            self._attr_target_temperature = temp_val
            self.async_write_ha_state()
            return True
        return False

    async def async_debug_dump(self):
        """傾印該內機的原始暫存器與解析欄位（供 debug_dump 服務 / diagnostics 使用）。"""
        out = {"unit_id": self._unit_id}
        try:
            caps = await self._gateway.safe_read_input_registers(
                caps_addr(self._g_idx, self._u_idx), 3, force=True)
            regs = await self._gateway.safe_read_input_registers(self._addr_read, 6, force=True)
        except Exception as err:  # noqa: BLE001
            out["error"] = f"read failed: {err}"
            return out

        if caps:
            out["caps_raw"] = list(caps)
            out["caps_parsed"] = {
                "capabilities_word": caps[0],
                "caps_31002": caps[1],
                "caps_31003": caps[2],
            }
        if regs:
            out["status_raw"] = list(regs)
            is_on = regs[0] & 1
            out["status_parsed"] = {
                "is_on": bool(is_on),
                "mode_raw": regs[1] & 0x0F,
                "target_temperature": self._to_signed(regs[2]) / 10.0,
                "current_temperature": self._to_signed(regs[4]) / 10.0,
                "fan_raw": (regs[0] >> 12) & 0x07,
                "swing_raw": (regs[0] >> 8) & 0x07,
                "force_stop": bool((regs[0] >> 2) & 0x01),
                "filter_status": (regs[1] >> 4) & 0x0F,
                "outdoor_mode": {0: "fan_only", 1: "heat", 2: "cool"}.get((regs[1] >> 8) & 0x0F),
                "cool_heat_authority": (regs[1] >> 14) & 0x03,
                "fault": bool((regs[3] >> 9) & 0x01),
                "warning": bool((regs[3] >> 10) & 0x01),
                "error_code_raw": ((regs[3] >> 4) & 0x1F, regs[3] & 0x0F),
                "temp_sensor_error": bool((regs[5] >> 8) & 0x01),
            }
        return out

    async def async_set_hvac_mode(self, hvac_mode):
        self._stage_command({"hvac_mode": hvac_mode})

    async def async_set_temperature(self, **kwargs):
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            self._stage_command({"temp": temp})

    async def async_set_fan_mode(self, fan_mode):
        self._stage_command({"fan_mode": fan_mode})

    async def async_set_swing_mode(self, swing_mode):
        self._stage_command({"swing_mode": swing_mode})

    async def async_turn_off(self):
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_turn_on(self):
        # 記住最後一次非 OFF 模式，點開回到該模式而非永遠 COOL
        mode = self._last_mode if self._attr_hvac_mode == HVACMode.OFF else self._attr_hvac_mode
        await self.async_set_hvac_mode(mode)

    async def async_will_remove_from_state(self):
        """實體移除時取消未 flush 的寫入計時器，避免對已移除實體寫入。"""
        if self._cancel_write_timer is not None:
            self._cancel_write_timer()
            self._cancel_write_timer = None
        self._pending_overlay = None
