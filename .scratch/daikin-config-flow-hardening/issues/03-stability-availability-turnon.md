# 03 — 穩定性：available + turn_on 記憶 + 輪詢跳過修正

**What to build:** 連續 5 次讀取失敗 → entity `available=False`，成功一次即恢復；`async_turn_on` 記住最後非 OFF 模式（in-memory）點開回到該模式；寫入後 5 秒只跳過「暫存器讀取」，available/通訊判斷仍照跑。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] 連續失敗達 `FAIL_THRESHOLD`(5) 才標 unavailable，成功即復原
- [ ] `async_turn_on` 回到 `_last_mode` 而非永遠 COOL
- [ ] 寫入後 5 秒內仍評估通訊/available，只跳過狀態暫存器讀取
