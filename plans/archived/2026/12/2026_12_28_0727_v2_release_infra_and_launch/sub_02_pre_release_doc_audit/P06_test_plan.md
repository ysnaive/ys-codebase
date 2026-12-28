# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

> **歸類說明**：本子計畫屬「純文檔、套件指南與組態脫敏健檢」，依 `standards-testing` 免新增單元測試，改以全倉靜態編譯／契約檢核、`D1`–`D4` 文檔嚴格檢核、全倉機密／個資掃描及 `sub_01` 實機 CLI 驗收覆蓋所有 `REV-XX`。

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 實機 CLI 驗收（`sub_01` 順帶） | 驗證 `dev -h`/`build -h`/`bump -h`、`dev release -h` 退出碼 3、`dev build dev --release --no-check --json` 確定性 SHA-256 與 `yscb.py`/`core` 雙邊 `https://dl.ysnaive.com/yscb` | REV-01 | `python yscb.py dev -h && python yscb.py dev build dev --release --no-check --json`（實測後清臨時 zip） |
| **ET-01** | 全倉機密／個資安全掃描 | 掃描 3,446 個已版控檔與 10 個未追蹤非忽略檔，確認 0 私鑰／Token／敏感檔名、0 殘留個人信箱與 0 私人 Drive Folder ID | REV-02 | 全倉 Regex 機密掃描 + `grep -rn "yi\.shi\.4589\|ys\.naive\.studio\.admin\|1MeDEInAzn11JobNbfA_6uQ2OPpRTGAhF"` |
| **RT-01** | 全倉模組與兩層文檔靜態閘門 | 10 目標嚴格契約與套件文檔視角檢核（0 `DOCS_PATH_POLLUTION` / `DOCS_INTERNAL_TAG_POLLUTION`）、48 篇託管文檔 `D1`–`D4` 嚴格檢核、4 模組 `@build` 熱部署與 `aw compile` / `aw release --force` | REV-01, REV-02 | `python yscb.py dev check --all --strict && python yscb.py aw compile && python yscb.py aw release --force && python yscb.py kdb docs check --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `doc-verifier` 實機確認 `dev build --release` 輸出 `sha256=c22a076130ee...`（與 `sha256sum` 一致並清臨時檔）、`dev release -h` 退出碼 3、`yscb.py` 與 `core/entrypoint.py` 皆為 `https://dl.ysnaive.com/yscb` | 2026-12-28 14:34 |
| **ET-01** | Passed | 3,446 已版控 + 10 未追蹤檔 0 敏感檔名、0 真實金鑰／Token；脫敏 `discuss_release_infra.md` 兩信箱並清空 `yscb/config/gdrive-workspace/config.project.json` `root_folder_id` 後重掃 0 命中 | 2026-12-28 14:53 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 PASS (0F/0W)；熱部署 `dev`、`agents-workflow-coding`、`gdrive-workspace`、`vscode-support` 後 `aw compile` OK（31 skills, 109 artifacts, 0W）、`aw release --force`（written=109, 0W）、`kdb docs check --strict` 48 篇託管文檔 0E/0W；0 簡體字／0 殘留舊 URL／0 舊 `dev release` | 2026-12-28 14:53 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：`[跳過/免測]` 開發者已確認 29 檔全倉文檔修繕、2 項個資／私人 ID 脫敏清空、`CHANGELOG.md` 延至 `sub_03` 定稿，並授權直接結案與提交（`sub_01` 已由 `doc-verifier` 實機覆核通過）
