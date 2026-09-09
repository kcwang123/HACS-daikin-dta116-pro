# Daikin DTA116 Pro — 使用說明

## 1. 安裝

- 依賴 **`pymodbus>=3.0.0`**（已在 `manifest.json` 的 `requirements` 宣告，HA 會自動安裝）。
- 放置方式：HACS 自訂倉庫，或手動把 `custom_components/daikin_dta116_pro/` 放到 HA 的 `config/custom_components/` 下，重啟。

## 2. 加入整合（config flow）

設定 → 裝置與服務 → 新增整合 → 搜尋 **Daikin DTA116 Pro**，填寫：

| 欄位 | 說明 |
|---|---|
| 主機位址 (host) | 網關 IP |
| 連接埠 (port) | 預設 `502` |
| 網關名稱 (name) | **自行命名**；同一台網關重加時要同名才能接回舊設定 |

- 提交時會做一次最佳努力連線測試（離線也能先建好，稍後背景探索）。
- 多台網關 → 分別「新增整合」多次。
- 加入後內機實體會在幾秒內出現（背景探索，不卡 HA 啟動）。

## 3. 進階選項（Configure）

點整合條目 → 設定，可調：

| 選項 | 預設 | 說明 |
|---|---|---|
| 啟用詳細除錯 (debug_enabled) | false | 開啟後對指定內機輸出 INFO 級通訊細節 |
| 除錯內機清單 (debug_unit_ids) | 空 | 逗號分隔的 `unit_id`（如 `1-03, 2-05`），或 `ALL` |

> 修改選項後 HA 會自動 reload 該 entry 使設定生效。

## 4. 實體與裝置

- 每台網關在 HA 中是一個 **Device**（識別符 = `host:port`），其下掛所有內機 **climate 實體**。
- entity `unique_id = {網關名稱}_{unit_id}`，穩定不變 → 樓層/區域/標籤/群組等設定可保留。
- 額外屬性（開發者工具可見）：`force_stop`、`filter_status`、`outdoor_mode`、`cool_heat_authority`、`fault`、`warning`、`error_code`、`temp_sensor_error`。

## 5. debug_dump 服務

開發者工具 → 服務 → `daikin_dta116_pro.debug_dump`：

| 欄位 | 說明 |
|---|---|
| entity_id | 指定單一 climate 實體（也可傳列表） |
| all | true = 傾印該整合下所有內機 |

執行後結果推播到 **HA 通知頁**（markdown 表格，含 caps 31001–31003 與 status 32001–32006 的原始暫存器 + 解析欄位），同時回傳資料供自動化使用。讀取失敗時會帶 `error` 欄位而非空白。

## 6. 診斷下載

整合頁 → 該網關 → 下載診斷資料，會取得同 `debug_dump` 的 JSON（含每台的 caps/status 解析），便於離線分析或回報問題。

## 7. broadcast_off 服務

`daikin_dta116_pro.broadcast_off`，欄位 `gateway_name`：批次關閉指定網關下所有內機（僅對「開啟中」的設備發送關機指令，保護內機 EEPROM）。

## 8. 常見問題

- **實體沒接回舊設定**：幾乎都是「網關名稱」與舊 YAML 的 `name` 不一致（YAML 沒寫 name 時預設 = host）。重新加入時用相同名字即可。
- **讀不到 / 一直 unavailable**：檢查 host/port/防火牆；用 `debug_dump` 看 raw 是否為空；連續 5 次讀取失敗才會標 unavailable，屬正常防抖。
- **下指令後 UI 秒變但冷氣晚幾秒才動**：正常。連續操作會合併 3 秒（`WRITE_COALESCE_INTERVAL`）只送最後一個值，見 modbus.md §9。
- **面板上的操作被 HA 蓋掉**：不會。寫入前會重讀實機、只覆蓋你動過的欄位（見 modbus.md §9）。
