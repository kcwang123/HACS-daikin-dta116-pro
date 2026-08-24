"""Daikin DTA116 Pro Climate Platform."""
import logging
import asyncio
import time
from datetime import timedelta
from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature
from homeassistant.const import UnitOfTemperature, ATTR_TEMPERATURE, PRECISION_TENTHS
from homeassistant.components.climate.const import HVACMode, FAN_AUTO, SWING_ON
from homeassistant.helpers.entity import DeviceInfo

from .const import (
    DAIKIN_TO_HA_STATE, HA_STATE_TO_DAIKIN,
    HA_SWING_TO_DAIKIN, DAIKIN_TO_HA_SWING,
    SWING_POS_1, SWING_POS_2, SWING_POS_3, SWING_POS_4, SWING_POS_5, SWING_STOP,
    CAP_FAN_ONLY, CAP_COOL, CAP_HEAT, CAP_AUTO, CAP_DRY,
    CAP_SWING_AUTO, CAP_SWING_SETTING, CAP_FAN_ADJUSTABLE,
    DOMAIN,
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

# 指令持續重送視窗：僅在 HA 自身下達指令後的這段時間內，
# 若輪詢發現實機狀態與指令不符才重送（對抗 DIII-NET 把指令退回）。
# 超過視窗仍不符，一律視為面板/外部手動變更，直接接受，不再 fallback 重送。
DEMAND_WINDOW = 30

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
        self._desired_ctrl = None  # 最近一次下達的目標狀態 (用於持續 demand 重送)
        self._demand_deadline = 0  # 持續重送的截止時間 (time.time() + 本機 demand_window)
        self._cmd_baseline = None  # HA 下指令「前」的實機狀態
        self._pending_confirm = False  # 指令尚未被輪詢確認生效 → 仍在「爭奪控制權」階段
        # 指令重送視窗：來自 options 的 demand_window，缺省用嚴謹預設值
        self._demand_window = getattr(self._gateway, "demand_window", DEMAND_WINDOW)

        # 可用性失敗計數
        self._fail_count = 0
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

    def _count_read_failure(self):
        """讀取失敗計數 +1；達門檻則標 unavailable。"""
        self._fail_count += 1
        if self._fail_count >= FAIL_THRESHOLD and self._attr_available:
            self._attr_available = False
            self.async_write_ha_state()

    def _note_read_ok(self):
        """讀取成功：清除失敗計數，若曾 unavailable 則恢復。"""
        if self._fail_count != 0:
            self._fail_count = 0
        if not self._attr_available:
            self._attr_available = True
            self.async_write_ha_state()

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
            self._daikin_to_fan = {raw: lbl for raw, lbl in fan_defs}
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
        just_wrote = time.time() - self._last_write_time < 5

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
                if self._attr_available:
                    self._attr_available = False
                    self.async_write_ha_state()
                return

            # 通訊正常 → 確保 available
            if not self._attr_available:
                self._attr_available = True
                self.async_write_ha_state()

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
            if fan_str and fan_str in self._attr_fan_modes:
                self._attr_fan_mode = fan_str
            else:
                self._attr_fan_mode = self._attr_fan_modes[0]

            # 擺葉狀態解析 (bit11=風向自動, bit8-10=風向位置)
            swing_auto = (reg0 >> 11) & 0x01
            s_raw = (reg0 >> 8) & 0x07
            if swing_auto:
                swing_str = SWING_ON
            else:
                swing_str = DAIKIN_TO_HA_SWING.get(s_raw, SWING_STOP)
            if swing_str in self._attr_swing_modes:
                self._attr_swing_mode = swing_str

            # 模式、設定溫度、目前溫度 (溫度為有號 16 位)
            d_mode = regs[1] & 0x0F
            self._attr_hvac_mode = DAIKIN_TO_HA_STATE.get(d_mode, HVACMode.FAN_ONLY) if is_on else HVACMode.OFF
            self._attr_target_temperature = self._to_signed(regs[2]) / 10.0
            self._attr_current_temperature = self._to_signed(regs[4]) / 10.0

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

            # HA 指令確認 / 持續 demand（面板優先，不 fallback）
            if self._desired_ctrl is not None:
                desired_mode, desired_fan, desired_swing, desired_temp = self._desired_ctrl
                actual_state = (
                    self._attr_hvac_mode,
                    self._attr_fan_mode,
                    self._attr_swing_mode,
                    round(self._attr_target_temperature, 1),
                )
                desired_state = (
                    desired_mode,
                    desired_fan,
                    desired_swing,
                    round(desired_temp, 1),
                )
                if actual_state == desired_state:
                    # 指令已確認生效 → HA 交出控制權，之後面板變更一律接受
                    self._pending_confirm = False
                elif self._pending_confirm and time.time() < self._demand_deadline:
                    # 尚未確認生效且在視窗內：實機把指令退回，重送一次
                    await self._push_full_state(
                        desired_mode, desired_fan, desired_swing, desired_temp,
                        demand=True,
                    )
                else:
                    # 已確認生效後才出現的差異（面板手動變更、或視窗外的退回），
                    # 兩者無法區分且以面板優先 → 接受新狀態，停止任何 fallback 強制
                    self._desired_ctrl = actual_state
                    self._pending_confirm = False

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

    async def _push_full_state(self, hvac_mode, fan_mode, swing_mode, temp_val, demand=False):
        # 僅在「使用者/HA 主動下指令」(非 demand 重送) 時才記錄基準狀態與刷新重送視窗，
        # 避免 demand 重送本身不斷延後視窗而變成永久強制。
        if not demand:
            self._cmd_baseline = (
                self._attr_hvac_mode, self._attr_fan_mode,
                self._attr_swing_mode, round(self._attr_target_temperature, 1),
            )
            self._demand_deadline = time.time() + self._demand_window
            # 進入「爭奪控制權」階段：指令尚未被輪詢確認生效前，才允許重送
            self._pending_confirm = True

        current_time = time.time()
        # [防抖] 阻擋 1 秒內的連發
        if current_time - self._last_write_time < 1.0:
            return True

        # --- 1. 目標狀態 (Target Payload) ---
        is_on = hvac_mode != HVACMode.OFF
        target_mode = hvac_mode if is_on else self._attr_hvac_mode
        # 若失去模式記憶，預設回送風，避免產生不合法 Enum
        if target_mode == HVACMode.OFF:
            target_mode = HVACMode.FAN_ONLY

        final_fan = FAN_AUTO if target_mode == HVACMode.DRY else fan_mode

        val_ctrl = self._build_packet_ctrl(is_on, target_mode, final_fan, swing_mode)
        val_mode = self._build_packet_mode(target_mode)
        val_temp = int(temp_val * 10) & 0xFFFF
        payload = [val_ctrl, val_mode, val_temp]

        # 記錄下達的目標狀態，async_update 用來做「持續 demand」重送 (DIII-NET 會退回)
        self._desired_ctrl = (hvac_mode, final_fan, swing_mode, temp_val)

        # --- 2. 物理對齊狀態 (JIT Sync Payload) ---
        curr_is_on = self._attr_hvac_mode != HVACMode.OFF
        curr_target_mode = self._attr_hvac_mode if curr_is_on else HVACMode.FAN_ONLY
        curr_fan = FAN_AUTO if curr_target_mode == HVACMode.DRY else self._attr_fan_mode

        curr_ctrl = self._build_packet_ctrl(curr_is_on, curr_target_mode, curr_fan, self._attr_swing_mode)
        curr_mode = self._build_packet_mode(curr_target_mode)
        curr_temp = int(self._attr_target_temperature * 10) & 0xFFFF
        curr_payload = [curr_ctrl, curr_mode, curr_temp]

        # --- 3. 發射邏輯 ---
        if payload != curr_payload:
            self._dbg("%s [JIT SYNC] Aligning Holding Regs: %s", self._log_prefix, curr_payload)
            await self._gateway.safe_write_registers(self._addr_write_base, curr_payload)
            await asyncio.sleep(0.15)  # 給予 DTA116 處理時間

        self._dbg(
            "%s [WRITE INIT] Addr: %s, Target Payload: %s, Hex: [Ctrl: %s, Mode: %s, Temp: %s]",
            self._log_prefix, self._addr_write_base, payload,
            hex(val_ctrl), hex(val_mode), hex(val_temp)
        )

        # 更新時間鎖定，阻擋後續 Task
        self._last_write_time = time.time()
        write_success = await self._gateway.safe_write_registers(self._addr_write_base, payload)

        self._dbg("%s [WRITE RESULT] Success: %s", self._log_prefix, write_success)

        if write_success:
            # 寫入後回讀 32001 狀態鏡像驗證 (跳過快取)
            await asyncio.sleep(0.7)
            verify = await self._gateway.safe_read_input_registers(self._addr_read, 6, force=True)
            if verify and not self._verify_state(verify, hvac_mode, final_fan, swing_mode, temp_val):
                _LOGGER.warning(
                    "%s Write verified but state mismatch (AC may not have applied): mode=%s fan=%s swing=%s temp=%s",
                    self._log_prefix, hvac_mode, final_fan, swing_mode, temp_val,
                )

            # 記住最後一次非 OFF 模式（供 async_turn_on 使用）
            if hvac_mode != HVACMode.OFF:
                self._last_mode = hvac_mode

            self._attr_hvac_mode = hvac_mode
            self._attr_fan_mode = final_fan
            self._attr_swing_mode = swing_mode
            self._attr_target_temperature = temp_val
            self.async_write_ha_state()
            return True
        return False

    def _verify_state(self, regs, hvac_mode, final_fan, swing_mode, temp_val):
        """比對 32001 狀態鏡像與預期指令 (回讀驗證)"""
        reg0 = regs[0]
        reg1 = regs[1]
        is_on = hvac_mode != HVACMode.OFF

        if ((reg0 & 1) != (1 if is_on else 0)):
            return False
        if not is_on:
            return True  # 關機時其餘欄位無意義，不比對

        # 模式 (狀態模式在 32002 bit0-3)
        expected_mode = HA_STATE_TO_DAIKIN.get(hvac_mode, 3)
        if (reg1 & 0x0F) != expected_mode:
            return False
        # 風量 (32001 bit12-14)
        if (reg0 >> 12) & 0x07 != self._fan_to_daikin.get(final_fan, 0):
            return False
        # 風向 (SWING_ON 需 bit11=1 且 bit8-10=7)
        if swing_mode == SWING_ON:
            if not ((reg0 >> 11) & 0x01) or ((reg0 >> 8) & 0x07) != 7:
                return False
        else:
            if (reg0 >> 8) & 0x07 != HA_SWING_TO_DAIKIN.get(swing_mode, 6):
                return False
        # 設定溫度 (有號，容差 0.1°C)
        if abs(self._to_signed(regs[2]) - int(temp_val * 10)) > 1:
            return False
        return True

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
        await self._push_full_state(hvac_mode, self._attr_fan_mode, self._attr_swing_mode, self._attr_target_temperature)

    async def async_set_temperature(self, **kwargs):
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp:
            await self._push_full_state(self._attr_hvac_mode, self._attr_fan_mode, self._attr_swing_mode, temp)

    async def async_set_fan_mode(self, fan_mode):
        await self._push_full_state(self._attr_hvac_mode, fan_mode, self._attr_swing_mode, self._attr_target_temperature)

    async def async_set_swing_mode(self, swing_mode):
        await self._push_full_state(self._attr_hvac_mode, self._attr_fan_mode, swing_mode, self._attr_target_temperature)

    async def async_turn_off(self):
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_turn_on(self):
        # 記住最後一次非 OFF 模式，點開回到該模式而非永遠 COOL
        mode = self._last_mode if self._attr_hvac_mode == HVACMode.OFF else self._attr_hvac_mode
        await self.async_set_hvac_mode(mode)
