# 03 — 共用 gateway key-builder

**What to build:** `f"{host}:{port}"` 這個網關唯一鍵目前在 `config_flow.py`（entry `unique_id`）與 `gateway.py`（`unique_key`）各建一次。在 `const.py` 新增 `gateway_key(host, port)`，兩處改呼叫它，避免重複表示。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] `const.py` 新增 `gateway_key(host, port) -> "host:port"`
- [ ] `config_flow.py` 的 entry unique_id 改用 `gateway_key(...)`
- [ ] `gateway.py` 的 `self.unique_key` 改用 `gateway_key(...)`
