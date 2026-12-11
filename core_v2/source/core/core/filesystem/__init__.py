"""職責邊界：定義 core.filesystem 領域根套件命名空間，統轄底層原語 fs、語意虛擬檔案系統 vfs、模組專屬儲存 storage 與宣告式空間引擎 space 四大子套件，本身不重匯出任何具體實作符號。
信任等級：純套件匯入邊界；路徑收納、Symlink/Reparse 阻斷與讀寫權限遮罩均委由 foundation 值物件與各子套件強制執行。
並發與跨平台 I/O 不變量：匯入期零磁碟 I/O、零全域可變狀態且 __all__ = ()，於 POSIX 與 Win32 皆具備確定性零副作用匯入語意。
"""

__all__: tuple[str, ...] = ()
