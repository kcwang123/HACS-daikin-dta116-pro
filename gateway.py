import logging
import asyncio
import time
from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from .const import (
    INTER_COMMAND_DELAY, CONST_MAX_BATCH_READ_SIZE,
    CAP_FAN_ONLY, CAP_COOL, CAP_HEAT,
)
from .register_map import parse_unit_id, caps_addr, ctrl_addr

_LOGGER = logging.getLogger(__name__)

# caps 讀取失敗時的保守預設：僅開放 OFF + 送風 + 冷氣 + 暖氣，基礎風速 (steps=1)
DEFAULT_CAPABILITIES = CAP_FAN_ONLY | CAP_COOL | CAP_HEAT | (1 << 12)

class ModbusPriorityLock:
    """自定義優先權非同步鎖：確保 Write 指令 (UI 點擊) 可無條件插隊到 Read 指令 (背景輪詢) 之前"""
    def __init__(self):
        self._active = False
        self._write_waiters = []
        self._read_waiters = []

    async def acquire(self, is_write):
        if not self._active and not self._write_waiters and (is_write or not self._read_waiters):
            self._active = True
            return

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        if is_write:
            self._write_waiters.append(fut)
        else:
            self._read_waiters.append(fut)
            
        try:
            await fut
        except asyncio.CancelledError:
            if fut in self._write_waiters:
                self._write_waiters.remove(fut)
            elif fut in self._read_waiters:
                self._read_waiters.remove(fut)
            if self._active and fut.done() and not fut.cancelled():
                self.release()
            raise

    def release(self):
        self._active = False
        while self._write_waiters:
            fut = self._write_waiters.pop(0)
            if not fut.done():
                self._active = True
                fut.set_result(None)
                return
        while self._read_waiters:
            fut = self._read_waiters.pop(0)
            if not fut.done():
                self._active = True
                fut.set_result(None)
                return


class DaikinGateway:
    def __init__(self, hass, host, name="Daikin Gateway", port=502, debug_enabled=False, debug_unit_ids=None, demand_window=30):
        self._hass = hass
        self._host = host
        self._port = port
        self._name = name
        self._slave_id = 1
        self._debug_enabled = debug_enabled
        self._debug_unit_ids = debug_unit_ids or []
        self.demand_window = demand_window
        self._client = ModbusTcpClient(host=self._host, port=self._port, timeout=10, retries=3)
        self._lock = ModbusPriorityLock()
        
        # [批次快取機制] 
        self._read_cache = {}
        self._read_cache_time = {}
        self._CACHE_TTL = 5.0 # 快取存活時間 5 秒
        self._units = []       # 發現的內機清單 (供 broadcast_off 使用)
        self._gw_status_cache = None   # 30001~30009 全域狀態快取 (離線/通訊偵測)
        self._gw_status_time = 0

    @property
    def name(self):
        return self._name

    def is_debug_enabled(self, unit_id):
        """供 entity 查詢該內機是否啟用詳細 debug log (隱藏內部 debug 設定)。"""
        if not self._debug_enabled:
            return False
        ids = self._debug_unit_ids
        if not ids:
            return False
        return "ALL" in ids or unit_id in ids

    def connect(self):
        return self._client.connect()

    def close(self):
        self._client.close()

    async def discover_units(self):
        """掃描 30002-30005 發現內機，並讀取 31001+ 獲取性能參數"""
        try:
            regs_conn = await self.safe_read_input_registers(address=1, count=4)
            if not regs_conn:
                return []

            units = []
            for i in range(4): 
                status_word = regs_conn[i]
                for bit in range(16):
                    if status_word & (1 << bit):
                        gw_num = i + 1
                        unit_num = bit 
                        unit_id = f"{gw_num}-{unit_num:02d}"
                        
                        cap_addr = caps_addr(i, unit_num)
                        caps_regs = await self.safe_read_input_registers(address=cap_addr, count=3)
                        caps_val = caps_regs[0] if caps_regs else DEFAULT_CAPABILITIES
                        caps_full = caps_regs if caps_regs and len(caps_regs) == 3 else None
                        
                        units.append({
                            "id": unit_id,
                            "capabilities": caps_val,
                            "caps_full": caps_full
                        })
            self._units = units
            return units
        except Exception as e:
            _LOGGER.error(f"Discovery failed: {e}")
            return []

    async def safe_read_input_registers(self, address, count, force=False):
        """具備透明批次快取 (Batch Cache) 的讀取方法。
        force=True 時跳過快取，直接發單次讀取 (用於寫入後回讀驗證)。"""
        
        # 判斷是否為內機狀態輪詢 (基底為 2000 起跳，且索求 6 Words)
        if address >= 2000 and count == 6 and not force:
            # 計算這是屬於哪一個群組 (0=網關1, 1=網關2...)
            g_idx = (address - 2000) // 96
            base_addr = 2000 + (g_idx * 96)

            # 在鎖內檢查 Cache：避免一台網關的 16 個 entity 同時過期時
            # 全部搶鎖各自發出完整批次讀 (驚群效應)。只有第一個會真正刷新，
            # 其餘在鎖內看到已刷新的快取直接回傳切片。
            await self._lock.acquire(is_write=False)
            did_io = False
            try:
                current_time = time.time()
                if g_idx in self._read_cache and (current_time - self._read_cache_time.get(g_idx, 0)) < self._CACHE_TTL:
                    # Cache 命中，直接從記憶體切割出這台內機的 6 Words
                    offset = address - base_addr
                    return self._read_cache[g_idx][offset : offset + count]

                # Cache 失效，強制發起大批次拉取 (依網關上限分塊讀取，拼滿 96 Words)
                did_io = True
                regs = []
                addr = base_addr
                remaining = 96
                while remaining > 0:
                    chunk = min(remaining, CONST_MAX_BATCH_READ_SIZE)
                    part = await self._hass.async_add_executor_job(
                        self._read_sync, addr, chunk, True
                    )
                    if not part:
                        regs = None
                        break
                    regs.extend(part)
                    addr += chunk
                    remaining -= chunk
                    if remaining > 0:
                        await asyncio.sleep(INTER_COMMAND_DELAY)

                if regs and len(regs) == 96:
                    # 寫入 Cache
                    self._read_cache[g_idx] = regs
                    self._read_cache_time[g_idx] = current_time
                    _LOGGER.debug("[BATCH READ] Gateway %s refreshed 96 words from addr %s", g_idx, base_addr)

                    offset = address - base_addr
                    result = regs[offset : offset + count]
                else:
                    result = None
            finally:
                # 僅在真正發生總線交易後才插入幀間延遲；快取命中不延遲
                if did_io:
                    await asyncio.sleep(INTER_COMMAND_DELAY)
                self._lock.release()

            return result

        # 非內機輪詢 (如 Discover 階段讀取 Capabilities)，走單次常規讀取
        await self._lock.acquire(is_write=False)
        try:
            return await self._hass.async_add_executor_job(
                self._read_sync, address, count, True
            )
        finally:
            await asyncio.sleep(INTER_COMMAND_DELAY)
            self._lock.release()

    async def get_gateway_status(self):
        """讀取 30001(適配器) + 30002-30005(連接) + 30006-30009(通訊) 一次並快取。
        30001~30009 為全域暫存器 (跨 4 台網關)，整組 9 words 連續，一次讀回。
        回傳 list[9] 或 None。快取 5 秒，避免每台內機輪詢都發命令 (F4)。"""
        now = time.time()
        cache = self._gw_status_cache
        if cache is not None and (now - self._gw_status_time) < self._CACHE_TTL:
            return cache

        await self._lock.acquire(is_write=False)
        try:
            # 等待鎖期間可能已被其他協程填好
            cache = self._gw_status_cache
            if cache is not None and (now - self._gw_status_time) < self._CACHE_TTL:
                return cache
            regs = await self._hass.async_add_executor_job(self._read_sync, 0, 9, True)
            if regs and len(regs) == 9:
                self._gw_status_cache = regs
                self._gw_status_time = now
                result = regs
            else:
                result = None
        finally:
            await asyncio.sleep(INTER_COMMAND_DELAY)
            self._lock.release()
        return result

    async def safe_write_registers(self, address, values):
        """高優先權的寫入方法 (UI 控制)"""
        await self._lock.acquire(is_write=True)
        try:
            return await self._hass.async_add_executor_job(
                self._write_registers_sync, address, values
            )
        finally:
            await asyncio.sleep(INTER_COMMAND_DELAY)
            self._lock.release()

    async def broadcast_off(self):
        """廣播全關：對每台已發現的內機寫入 OFF 控制字"""
        units = getattr(self, "_units", [])
        if not units:
            _LOGGER.warning("broadcast_off called but no units discovered")
            return False

        success = True
        for unit in units:
            if '-' not in unit["id"]:
                continue
            g_idx, u_idx = parse_unit_id(unit["id"])
            addr = ctrl_addr(g_idx, u_idx)
            # word0: pwr=0 (關); word1: mode=3(auto); word2: temp=250(25.0°C)
            payload = [0, 3, 250]
            ok = await self.safe_write_registers(addr, payload)
            if not ok:
                success = False
        return success

    def _read_sync(self, address, count, use_input_registers=False):
        if not self._client.connected:
            self._client.connect()
        try:
            try:
                # 新版 pymodbus: slave= 參數
                if use_input_registers:
                    result = self._client.read_input_registers(
                        address=address, count=count, slave=self._slave_id)
                else:
                    result = self._client.read_holding_registers(
                        address=address, count=count, slave=self._slave_id)
            except TypeError:
                # 舊版 pymodbus: device_id= 參數（版本無關相容）
                if use_input_registers:
                    result = self._client.read_input_registers(
                        address=address, count=count, device_id=self._slave_id)
                else:
                    result = self._client.read_holding_registers(
                        address=address, count=count, device_id=self._slave_id)

            if result.isError():
                self._client.close()
                return None
            return result.registers
        except Exception:
            self._client.close()
            return None

    def _write_registers_sync(self, address, values):
        if not self._client.connected:
            self._client.connect()
        try:
            try:
                result = self._client.write_registers(
                    address=address, values=values, slave=self._slave_id)
            except TypeError:
                result = self._client.write_registers(
                    address=address, values=values, device_id=self._slave_id)
            if result.isError():
                self._client.close()
                return False
            return True
        except Exception as e:
            _LOGGER.error(f"Exception during Write (FC16): {e}")
            self._client.close()
            return False