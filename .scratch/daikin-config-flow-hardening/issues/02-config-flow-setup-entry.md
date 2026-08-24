# 02 — config flow + setup_entry（YAML 並存）

**What to build:** 使用者從「整合」UI 新增網關（host/port/name，含連線測試、允許離線建 entry）；`options` 流程調 demand_window / debug；`manifest` 加 `config_flow: true` + `requirements` + `translations`；`__init__` 加 `async_setup_entry` / `async_unload_entry` / `async_migrate_entry`，discovery 改背景 task；`climate.py` 加 `async_setup_entry` 入口。此階段暫保留 YAML 路徑並存。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] `manifest.json` 含 `config_flow: true` 與 `requirements: ["pymodbus>=3.0.0"]`
- [ ] `config_flow.py` 提供 user / options 步驟與 `translations`
- [ ] `async_setup_entry` 建立 gateway、forward climate、背景探索內機
- [ ] `async_unload_entry` 關閉 Modbus socket
- [ ] UI 新增網關後內機實體出現
