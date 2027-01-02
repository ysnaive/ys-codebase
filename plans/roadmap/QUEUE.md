# 任務排程佇列 (Task Queue)

1. 零接觸環境自癒與自動物化收斂：(1) 受信任 Provider（官方預設 URL／倉內本地路徑／本機已信任來源＋強制 SHA-256 校驗）偵測模組版本漂移或缺漏及 Tier-1 .venv 未就緒時全自動執行 restore 並連動重物化，僅未知外部 URL 退回 [GATED] 確認；(2) agents-workflow 補齊對 config://agents-workflow/ 直接改檔與 git pull 之雙軌自動追趕（Daemon 監聽 SPACE_UPDATED + doctor/aw 前景指紋過期自動補物化，編譯失敗採 Fail-Safe 保留上一版完好 Layer-2 產物並提示 aw compile）；(3) 全面拔除 AGENTS.md、manual-yscb-dev、dev-mod-guardrails、how-to-config-yscb 中冗餘的手動 aw release 提示，僅於 skill-creator 保留 aw compile 靜態門禁檢查。
