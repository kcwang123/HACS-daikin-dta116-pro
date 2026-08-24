# 01 — 抽出 _set_available 可用性寫入 helper

**What to build:** `climate.py` 中「標 available/unavailable」目前散落在 `_count_read_failure()`、comm_error 分支內聯、`_note_read_ok()` 三處（各含 `self._attr_available = ...; self.async_write_ha_state()`）。抽出 `_set_available(value)` 統一處理「狀態改變才推送」，三處改呼叫它。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] 新增 `_set_available(self, value)`：僅在 `self._attr_available != value` 時更新並 `async_write_ha_state()`
- [ ] `_count_read_failure` / comm_error 分支 / `_note_read_ok` / 通訊正常確認處改用 `_set_available`
- [ ] 行為不變（仍只在狀態翻轉時推送）
