"""跨平台當前進程常駐記憶體（RSS）探測原語（統一正規化為 KiB）。

職責邊界：
- 負責：對外提供當前進程即時 RSS 查詢入口，底層跨平台 ABI 委派 `core.foundation._rss_abi` 維持與 `proc.py` 一致。
- 不負責：跨 PID 進程樹監控（歸屬 `proc.py`）。
"""

from __future__ import annotations

from core.foundation._rss_abi import read_current_process_rss_kb


def read_process_rss_kb() -> int:
    """輸入前提：無參數，跨平台隨時可呼叫。核心轉換與 I/O：委派共用底層 RSS ABI 讀取當前進程即時常駐記憶體（KiB）。回傳保證與拋錯條件：回傳非負純 `int`（KiB），絕不拋出例外。"""
    return read_current_process_rss_kb()
