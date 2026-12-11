"""Core 2.0 受管微內核根套件門面。
職責邊界：定義 core 頂層套件命名空間，統轄 foundation、filesystem、metadata、packaging、execution 與 surface 六大單向依賴領域，本身不匯出實作符號。
信任等級：純套件命名空間，所有外部組態、IPC、VFS 與命令列輸入均由對應子領域邊界守門。
並發與 I/O：匯入期零磁碟／網路 I/O、零全域可變狀態且 __all__ = ()。
"""

__all__: tuple[str, ...] = ()
