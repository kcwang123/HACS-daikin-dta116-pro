# 05 — debug_dump 服務 + 通知 + 診斷下載

**What to build:** 新增 `debug_dump` service（`entity_id` 或 `all: true`）→ 產生 HA 通知頁可看的 markdown 表格（caps 31001–31003 原始值 + 解析欄位，以及即時狀態 32001–32006），同時回傳資料；並接 `async_get_diagnostics`（entry 層級）提供「下載診斷資料」。`services.yaml` 加欄位定義。

**Blocked by:** 02 — config flow + setup_entry（gateway / hass.data 結構就位）

**Status:** ready-for-agent

- [ ] `debug_dump` 服務可指定單一實體或 all，並推播 Persistent Notification
- [ ] 通知內含 caps 與 status 的原始暫存器與解析欄位
- [ ] 整合頁的「下載診斷資料」回傳相同資料
