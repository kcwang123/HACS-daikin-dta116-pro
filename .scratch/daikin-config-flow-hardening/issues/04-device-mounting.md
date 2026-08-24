# 04 — 內機 entity 掛載到網關 Device

**What to build:** 每台網關建一個 Device（`identifiers=(DOMAIN, name)`），其下所有內機 entity 透過 `device_info` 掛載；`unique_id` 不變，現有 entity 層級樓層/位置/標籤/群組全部保留，且可在裝置頁對網關設樓層讓內機繼承。

**Blocked by:** 02 — config flow + setup_entry（網關 Device 由 entry 建立）

**Status:** ready-for-agent

- [ ] entity 具備 `device_info` 指向所屬網關 Device
- [ ] `unique_id` 與先前一致，舊設定（樓層/位置/群組）不流失
- [ ] 裝置頁可見網關 Device 及其下內機
