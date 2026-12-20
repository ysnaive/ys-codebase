"""職責：metadata 根套件(含 config/contributes)，__all__=() 不含實作。
信任：無外部入口，強制自子套件匯入。
並發與 I/O：無狀態、無鎖、零 I/O。
"""

__all__: tuple[str, ...] = ()
