# 01 — pymodbus 呼叫版本無關化

**What to build:** `gateway.py` 的 `device_id=` / `slave=` 呼叫改成先試 `slave=` 再退 `device_id=`（或反之），讓整合在任意 pymodbus 3.x 版本下都不會因參數名錯誤而靜默全掛。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] `read_input_registers` / `read_holding_registers` / `write_registers` 先以 `slave=` 呼叫
- [ ] 收到 `TypeError` 時改以 `device_id=` 呼叫
- [ ] 讀寫在舊版與新版 pymodbus 下均正常運作
