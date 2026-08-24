# 從 YAML 遷移到 UI（config flow）

本整合已移除 YAML 讀取，改為 UI（config flow）管理。本文件說明如何把舊的 `configuration.yaml` 設定搬到 HA 介面，並**保住原有的樓層/位置/群組設定**。

## 核心原則

- entity 的 `unique_id = {網關名稱}_{unit_id}` 維持不變。
- HA 的樓層/區域/標籤/群組設定存在 **entity registry**，以 `unique_id` 為鍵，與「當初是 YAML 還是 UI 提供」無關。
- 因此只要遷移後的「網關名稱」與舊 YAML 的 `name` **完全一致**，設定就會自動接回。

## YAML → UI 欄位對照

| 舊 YAML | 現在去哪設定 |
|---|---|
| `gateways[].host` | UI「主機位址」 |
| `gateways[].port` | UI「連接埠」(預設 502) |
| `gateways[].name` | UI「網關名稱」(**必須等於舊 name**；若舊 YAML 沒寫 name，預設 = host) |
| 頂層 `demand_window` | 整合加好後 → 設定 → 指令重送視窗 |
| `debug_enabled` / `debug_unit_ids` | 同上 → 啟用詳細除錯 / 除錯內機清單 |

## 操作步驟（順序很重要）

1. 打開 HA 檔案編輯器，開 `configuration.yaml`，**記下每個網關的 host / port / name**。
2. 刪除整個 `daikin_dta116_pro:` 區塊並存檔。
3. **重啟 HA**（讓舊實體變 orphan 但 registry 仍在；不要只 reload YAML）。
4. 設定 → 裝置與服務 → 新增整合 → 搜 `Daikin DTA116 Pro`，依對照表填入（name 務必相同）。多台網關就加多次。
5. 內機實體會在幾秒內出現，並自動掛回原本的樓層/位置/群組。
6. 如需非預設的 `demand_window` 或 debug，進整合的「設定」調整。

## 驗證

- 開發者工具 → 服務 `daikin_dta116_pro.debug_dump`，`all: true` → HA 通知頁會列出每台內機的 caps(31001–31003) 與 status(32001–32006) 原始值，確認讀得到。
- 檢查實體的樓層/區域/群組是否保留。

## 地雷

- **YAML 沒拔就先加 UI** → 同 unique_id 衝突，HA 可能停用其一。務必「先拔 → 重啟 → 再加」。
- **名字大小寫/空白不一致** → 接不回舊設定（unique_id 對不上）。
- `demand_window` 預設就是 30，與舊行為相同，沒改就不用動。
