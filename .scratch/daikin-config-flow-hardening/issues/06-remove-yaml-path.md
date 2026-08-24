# 06 — 移除 YAML 路徑

**What to build:** 刪除 `__init__.py` 的 YAML 讀取路徑（`async_setup` 中的 `config[DOMAIN]` 解析與 `async_load_platform` 探索），僅保留 config flow 一種設定方式。

**Blocked by:** 02 — config flow + setup_entry（先有 config flow 才能移除 YAML）

**Status:** ready-for-agent

- [ ] `__init__.async_setup` 不再讀取 YAML `gateways` 區塊
- [ ] 不再使用 `async_load_platform`
- [ ] 僅能經由 UI 新增/管理網關
