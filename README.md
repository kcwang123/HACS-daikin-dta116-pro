# Daikin DTA116 Pro (Modbus) — Home Assistant 整合

透過 **Daikin DTA116A621 Modbus TCP 網關**控制大金 DIII-NET 冷氣內機的自訂 Home Assistant 整合。

## English overview

An independent Home Assistant integration for Daikin DIII-NET indoor units via the DTA116A621 Modbus TCP gateway. It exposes discovered units through Home Assistant's configuration flow and device model, derives available controls from device capabilities, respects changes made at room panels, and uses a bounded retry window and communication-failure handling. Diagnostics are available to troubleshoot integration behavior. Requires a reachable compatible gateway and Home Assistant 2024.2 or later, as documented below. Hardware and firmware compatibility beyond this configuration must be verified separately.

[Usage and troubleshooting](docs/usage.md) · [Protocol reference](docs/modbus.md) · [Migration](docs/migration.md)

## 功能

- **UI 設定（config flow）**：網關用 HA 介面新增，host/port/name + 選項（demand_window、debug），不再需要 YAML。
- **每網關 16 台內機**：自動探索，能力位元（31001）決定可用的模式/風速/風向。
- **面板優先**：HA 指令確認生效後交出控制權；房間面板手動變更一律被接受，不會被 HA 蓋回來。
- **指令重送視窗**：對抗 DIII-NET 把一次性命令退回，僅在 `demand_window`（預設 30s）內重送。
- **離線防抖**：通訊異常位元立即標 unavailable；瞬斷連續 5 次失敗才標，成功即恢復。
- **debug_dump 服務**：傾印指定（或全部）內機的 31001–31003 / 32001–32006 原始暫存器與解析欄位到 HA 通知頁。
- **診斷下載**：整合頁可下載診斷 JSON。
- **broadcast_off**：批次關閉網關下所有開啟中的內機（保護 EEPROM）。
- **裝置化**：每網關一個 Device，內機掛其下，樓層/區域可繼承。

## 安裝

### HACS（建議）

1. HACS → 自訂儲存庫 → 類別 `Integration` → 填入本 repo URL。
2. 安裝後重啟 HA。

### 手動

把 `custom_components/daikin_dta116_pro/` 複製到 HA 的 `config/custom_components/` 下，重啟。

## 加入整合

設定 → 裝置與服務 → 新增整合 → 搜尋 **Daikin DTA116 Pro**：

| 欄位 | 說明 |
|---|---|
| 主機位址 | 網關 IP |
| 連接埠 | 預設 `502` |
| 網關名稱 | 自行命名；**重新加入時要用同名**才能接回舊實體設定 |

詳細選項與服務用法見 [`docs/usage.md`](docs/usage.md)。

## 文件

- [`docs/usage.md`](docs/usage.md) — 安裝、設定、服務使用說明
- [`docs/modbus.md`](docs/modbus.md) — Modbus 通訊欄位（30001/31001/32001/42001 位元對照）與運作原理
- [`docs/migration.md`](docs/migration.md) — 從舊版 YAML 設定遷移到 UI 的步驟

## 需求

- Home Assistant ≥ 2024.2
- 網路上可達的 Daikin DTA116A621 網關（Modbus TCP，slave id = 1）

## License

程式碼以 MIT 提供。Daikin 與 DIII-NET 為 Daikin Industries, Ltd. 的商標；本專案與原廠無隸屬關係。
