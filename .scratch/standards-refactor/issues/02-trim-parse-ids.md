# 02 — 精簡 _parse_ids 死分支

**What to build:** `__init__.py` 的 `_parse_ids(raw)` 仍有 `isinstance(raw, list)` 分支，但 `config_flow.py` 的 options schema 已將 `debug_unit_ids` 定為 `str`，list 分支是死的。刪除 list 分支，只保留「空值→[]、否則逗號拆分並 strip」。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] `_parse_ids` 移除 `isinstance(raw, list)` 分支
- [ ] 僅處理 `str`（空→[]，否則 comma-split + strip）
- [ ] `debug_unit_ids` 在 options 中仍為字串，行為不變
