"""Register address mapping helpers for the Daikin DTA116 Modbus gateway.

集中所有內機位址的魔術數字計算，避免散布在 gateway.py / climate.py 各處
而造成偏移公式漂移。位址以 0-based 表示 (Modbus 協議位址 = 暫存器號 - 30001/40001)。
"""

# 0-based 基底位址
BASE_CAPS = 1000      # 31001 能力暫存器系列
BASE_CTRL = 2000      # 42001 控制暫存器系列
BASE_STATUS = 2000    # 32001 狀態暫存器系列

# 每台內機 words 數 / 每台網關內機數 (導出 48/96 的 stride)
WORDS_PER_UNIT = 3     # 能力、控制每台 3 words
WORDS_PER_STATUS = 6   # 狀態每台 6 words
UNITS_PER_GW = 16      # 每網關 16 台


def parse_unit_id(unit_id):
    """'g-uu' -> (g_idx, u_idx)。g_idx 為 0-based (網關1=0)，u_idx 為 0~15。"""
    parts = unit_id.split('-')
    return int(parts[0]) - 1, int(parts[1])


def caps_addr(g_idx, u_idx):
    """31001 系列能力暫存器 (每台 3 words)。"""
    return BASE_CAPS + (g_idx * WORDS_PER_UNIT * UNITS_PER_GW) + (u_idx * WORDS_PER_UNIT)


def ctrl_addr(g_idx, u_idx):
    """42001 系列控制暫存器 (每台 3 words)。"""
    return BASE_CTRL + (g_idx * WORDS_PER_UNIT * UNITS_PER_GW) + (u_idx * WORDS_PER_UNIT)


def status_addr(g_idx, u_idx):
    """32001 系列狀態暫存器 (每台 6 words)。"""
    return BASE_STATUS + (g_idx * WORDS_PER_STATUS * UNITS_PER_GW) + (u_idx * WORDS_PER_STATUS)


def conn_status_index(g_idx):
    """在 get_gateway_status() 回傳的 9-word 陣列中，連接狀態 (30002+) 的索引。"""
    return 1 + g_idx


def comm_status_index(g_idx):
    """在 get_gateway_status() 回傳的 9-word 陣列中，通訊狀態 (30006+) 的索引。"""
    return 5 + g_idx
