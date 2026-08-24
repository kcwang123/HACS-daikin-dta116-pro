# Daikin DTA116 Pro — Modbus 通訊欄位與原理

> 本文件依**程式碼實作**與原始註解中引用的手冊章節（4-1-3 / 4-2-2 / 5.）整理。
> 實際位元意義請以原廠手冊《DAIKIN 大金空調網關程式設計師手冊 DTA116A621》最終校對；本表標註 `(手冊章節)` 處為推導來源。

## 1. 通訊概觀

- 協定：**Modbus TCP**，預設 port `502`，slave id = `1`。
- 讀取用 **Input Register (FC04)**：能力 `31001`、狀態 `32001`、全域狀態 `30001`。
- 寫入用 **Holding Register (FC16)**：控制 `42001`。
- 一台網關最多 **16 台內機**（unit 0–15）；整合最多 **4 台網關**（gateway 0–3）。
- HA 每 `SCAN_INTERVAL = 15s` 輪詢；每台網關的 16 台內機狀態（96 words）以 **5 秒批次快取**一次拉滿，避免驚群。
- 控制指令寫 3 個 holding words（42001–42003），寫後 0.7s 回讀 32001 鏡像驗證。

## 2. 全域狀態 30001–30009（跨 4 台網關，一次讀 9 words）

| 暫存器 | 內容 | 備註 |
|---|---|---|
| 30001 | 適配器狀態 | |
| 30002–30005 | 連接狀態（每台網關 1 word，16 bit = 16 台內機） | `conn_status_index(g) = 1+g`，bit = 1 表示已連接 |
| 30006–30009 | 通訊狀態（每台網關 1 word） | `comm_status_index(g) = 5+g`，**bit = 1 表示「通信異常」**（負邏輯，與連接位相反，手冊 4-1-3） |

## 3. 能力暫存器 31001–31003（每台內機 3 words）

基底 `31001`，每台網關 48 words（16×3），單台 stride 3。

| Word | 欄位 | 位元 | 意義 |
|---|---|---|---|
| 31001 | 能力字 | bit0 | 送風能力 `CAP_FAN_ONLY` |
| | | bit1 | 冷氣 `CAP_COOL` |
| | | bit2 | 暖氣 `CAP_HEAT` |
| | | bit3 | 自動 `CAP_AUTO` |
| | | bit4 | 除濕 `CAP_DRY` |
| | | bit7 | 風向自動 `CAP_SWING_AUTO` |
| | | bit11 | 風向設定 `CAP_SWING_SETTING` |
| | | bit12–14 | 風量段數 `steps`（0–5；6/7 無資料/無段） |
| | | bit15 | 風速可調 `CAP_FAN_ADJUSTABLE` |
| 31002 | 溫度上下限 | byte0 (0–7) | 製冷上限 `cool_hi` |
| | | byte1 (8–15) | 製冷下限 `cool_lo` |
| 31003 | 溫度上下限 | byte0 | 製熱上限 `heat_hi` |
| | | byte1 | 製熱下限 `heat_lo` |

溫度值為有號 8-bit（°C）。用於決定 `min_temp` / `max_temp`。

## 4. 狀態暫存器 32001–32006（每台內機 6 words）

基底 `32001`，每台網關 96 words（16×6），單台 stride 6。

| Word | 欄位 | 位元 / 範圍 | 意義 |
|---|---|---|---|
| 32001 (reg0) | 電源 | bit0 | 1=運轉 / 0=停止 |
| | 強制停止 | bit2 | `force_stop` |
| | 風向位置 | bit8–10 | 風向 raw（對照 `HA_SWING_TO_DAIKIN`） |
| | 風向自動 | bit11 | 1=風向自動（SWING_ON） |
| | 風量 | bit12–14 | 風量段 raw（對照 `SEGMENT_FAN`） |
| 32002 (reg1) | 模式 | bit0–3 | 運轉模式 raw（0 送風/1 暖/2 冷/3 自/7 除濕） |
| | 濾網 | bit4–7 | `filter_status` |
| | 室外機模式 | bit8–11 | `outdoor_mode`（0 送風/1 暖/2 冷） |
| | 冷熱權限 | bit14–15 | `cool_heat_authority` |
| 32003 (reg2) | 設定溫度 | 有號 16-bit | `target_temp = raw/10` |
| 32004 (reg3) | 故障 | bit9 | `fault` |
| | 警告 | bit10 | `warning` |
| | 異常碼 | bit0–3 (code1) / bit4–8 (code2) | 見 §6 異常代碼對照 |
| 32005 (reg4) | 目前溫度 | 有號 16-bit | `current_temp = raw/10` |
| 32006 (reg5) | 感溫器異常 | bit8 | `temp_sensor_error` |

## 5. 控制暫存器 42001–42003（每台內機 3 words，Holding）

基底 `42001`，每台網關 48 words（16×3），單台 stride 3。

| Word | 欄位 | 位元 | 意義 |
|---|---|---|---|
| 42001 (ctrl) | 運轉/停止 | bit0 | 1=運轉 / 0=停止 |
| | 運轉模式 | bit4–7 | 模式 raw（退避：0→2 因 0 為保留） |
| | 風向位置 | bit8–10 | 風向 raw |
| | 風向自動 | bit11 | 1=風向自動 |
| | 風量 | bit12–14 | 風量 raw |
| 42002 (mode) | 設定模式 | bit0–3 | 模式 raw；bit8–11 濾網復位（0=不復位） |
| 42003 (temp) | 設定溫度 | 有號 16-bit | `int(temp*10) & 0xFFFF` |

## 6. 風量段數對照（手冊 4-2-2）

`steps = (caps >> 12) & 0x07` 決定 UI 風速選項與 raw 值：

| steps | 選項（label, raw） |
|---|---|
| 0 | Auto(0) |
| 1 | Auto(0), High(6) |
| 2 | Auto(0), Low(1), High(6) |
| 3 | Auto(0), Low(1), Med(3), High(6) |
| 4 | Auto(0), Low(1), Med(2), High(3) |
| 5 | Auto(0), LL(1), L(2), M(3), H(4), HH(5) |

## 7. 異常代碼對照（手冊 5.）

`code2`（高位）在前、`code1`（低位）在後，各值對應字母：

```
0:A 1:C 2:E 3:H 4:F 5:J 6:L 7:P 8:U 9:9
10:8 11:7 12:6 13:5 14:4 15:3 16:2 17:1 18:0
19:G 20:K 21:M 22:N 23:R 24:T 25:V 26:W 27:X 28:Y 29:Z 30:* 31:空
```

## 8. 網址計算（register_map.py）

```
g_idx = gateway-1 (0-based)         u_idx = unit 編號 (0–15)
caps_addr   = 1000 + g_idx*48 + u_idx*3      # 31001 系列
ctrl_addr   = 2000 + g_idx*48 + u_idx*3      # 42001 系列 (holding)
status_addr = 2000 + g_idx*96 + u_idx*6      # 32001 系列
conn_status_index(g) = 1 + g                 # 30002+
comm_status_index(g) = 5 + g                # 30006+
```

## 9. 大約的原理（DIII-NET 與重送視窗）

- **DIII-NET 退回**：大金內機在收到一次性命令後，於下一輪狀態同步時可能把風速/風向退回舊值。因此下指令後，輪詢若發現「實機狀態 ≠ 剛下達的目標」，**且仍在 `demand_window`（預設 30s）內**，會重送一次對抗退回。
- **面板優先**：一旦輪詢確認指令「已生效」（actual == desired），HA 立即交出控制權；之後任何差異（面板手動變更）一律接受、**不再 fallback**。這避免「房間面板關機 → HA 又自動重開」的打架。
- **離線判斷**：`comm_error` 位元（30006+）為明確異常信號 → 立即標 unavailable；瞬斷讀取失敗則累計 **5 次**才標 unavailable，成功一次即恢復。
- **批次快取**：同一網關 16 台內機的 32001 狀態（96 words）一次讀滿並快取 5s，各 entity 輪詢時切片取自己的 6 words，降低總線壓力。
