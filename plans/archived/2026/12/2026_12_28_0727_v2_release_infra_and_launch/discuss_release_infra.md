# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：為 `ys-codebase` 2.0 正式發版建立跨倉統一之 `ysnaive` 品牌公開 Registry 基礎設施與自動化 CI/CD 發布管線，同時根治 GitHub 倉庫二進位 `.zip` 膨脹問題，並將高成本 `--all-scopes` E2E 與未來多平台（Linux/Windows/macOS）測試移交 GitHub Actions 守門。
- **既有資產復用與查重 (Reuse Discovery)**：
  - `Core 2.0` 之 `ProviderClient`（`yscb/source/core/core/packaging/installer/`）原生消費任何帶路徑前綴之標準靜態 HTTPS 目錄（`<url>/<mod>/index.json`、`<mod>/<ver>.zip`、`yscb.py`、`yscb.py.sha256`），接入 GCS + 自訂網域零改動。
  - `dev/builder.py::package_module_zip_bytes(for_release=True)` 已具備確定性三契約編譯與封裝能力；v1 `main:.github/workflows/{ci,release-publish}.yml` 已驗證「Git 僅版控 `index.json` → 雙段式 CI 自動偵測升版並驗 SHA-256」模式。
  - 既有 `gcp-support` 生態與開發者 Google AI Ultra 月度 GCP Credits（\$40～\$100/月）+ GCS Always Free 額度可直接承載託管需求。
- **明確排除邊界 (Explicitly Excluded)**：
  - 私有／未公開模組之認證 Registry（本階段維持於各自母倉走 `@build` 隨 Git 推進，暫不處理私有託管）。
  - 下游 v2 模組開發手冊（`manual-yscb-dev`）與全倉 Skill 打磨（另立獨立計畫 `v2_full_repo_skill_polish` 處理）。
  - 兄弟專案 `website` 前端站本體實作（僅對齊共享網域與 `dl.<domain>` 子域規範）。
- **影響範圍與依賴邊界**：
  - `yscb.py`（`DEFAULT_PROVIDER_URL`、`DEFAULT_SELF_UPDATE_URL`）與 `yscb/source/core/core/surface/cli/entrypoint.py`（`CLI_DEFAULT_PROVIDER_URL`、`CLI_DEFAULT_SELF_UPDATE_URL`）。
  - `yscb/source/dev/`（提供輕量確定性重現打包入口供 CI 呼叫，避免重寫 zip 腳本；停用預設滾動刪舊）。
  - `.gitignore`（忽略 `yscb/release/*/*.zip`，僅版控純文字 `index.json`）與 `.github/workflows/{ci,release-publish}.yml`。
  - 外部雲端資源：品牌網域申請與 DNS/HTTPS 配置、單一 GCS Bucket（`dl.<domain>`）、GCP Workload Identity Federation (WIF) 與 Budget Alert。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（統一品牌公開 Registry 託管平台與帳號權責分離）**：採用 **Google Cloud Storage (GCS)** 作為 `ysnaive` 品牌統一公開發布儲存區。Cloudflare（網域主權）歸屬 **Studio Admin 帳號**；GCP 建立 Studio 專屬專案 **`ysnaive-studio`**（帳單連結個人 Billing 帳號以套用 Google AI Ultra 月度 Credits 並設非折抵原始用量 Budget Alert，同時授予 Studio Admin 帳號專案 Owner）。
- **DR-02（品牌網域、`dl.ysnaive.com` HTTPS 前端與目錄拓撲 — 階段一已完成）**：
  - 已於 Cloudflare Registrar 完成 **`ysnaive.com`** 註冊並通過 Google Search Console 網域驗證。
  - 已建立同名 GCS Bucket **`gs://dl.ysnaive.com`**（`us-west1`、`STANDARD`、Uniform bucket-level access、`allUsers: roles/storage.objectViewer`）。
  - 採 **Cloudflare Proxy（橘雲）CNAME `dl` → `c.storage.googleapis.com`**；主站全域 SSL 設為 `Full (strict)`，針對 `dl.ysnaive.com` 單設 Configuration Rule SSL = `Full`（實測 `https://dl.ysnaive.com/` 回應 `HTTP/2 200` + HTTP/3）。
  - 頂層產品線目錄規範：`/yscb/`（YSCB 2.0 統一公開 Provider）、`/yslib/`、`/brook-keeper/`、`/assets/`；預設 Provider URL 釘死為 **`https://dl.ysnaive.com/yscb`**，Self-Update URL 為 **`https://dl.ysnaive.com/yscb/yscb.py`**。
- **DR-03（雙段式 GitHub Actions CI + GCP WIF 零金鑰發布管線 — WIF 已完成，CI 細節留待 `sub_03` 討論）**：
  - Git 僅版控純文字 `yscb/release/<mod>/index.json`（`.gitignore` 已排除 `/yscb/release/**/*.zip`、`yscb.py`、`yscb.py.sha256`）。
  - 已於 `ysnaive-studio` 建置 WIF Pool `github-actions` + OIDC Provider `github`（鎖定 `assertion.repository_owner == 'ysnaive'`）與專用 SA `yscb-release-publisher@ysnaive-studio.iam.gserviceaccount.com`（僅具 `gs://dl.ysnaive.com` 之 `roles/storage.objectUser` 且受 IAM Condition `startsWith("projects/_/buckets/dl.ysnaive.com/objects/yscb/")` 限制，並已綁定 `ysnaive/ys-codebase` 與存入 Repo Secrets `GCP_WIF_PROVIDER`、`GCP_WIF_SERVICE_ACCOUNT`）。
  - CI 觸發分支與多平台細節留待 `sub_03` 討論拍板後實作；CI 冷啟動直接複用 `scripts/bootstrap_cabin.py`。
- **DR-04（`dev` 建置／升版指令職責重構）**：
  - 消除 `build` / `release` 字面重疊：統一建置入口為 **`dev build <mod> [--release]`**（`[CONDITIONAL]`），預設產開發包 `module.build://<mod>/<ver>.build.zip`，帶 `--release` 時執行 `for_release=True` 無副作用重現打包至 `module.release://<mod>/<ver>.zip`（不讀 `.changes/`、不改 `manifest.json` 與 `index.json`），供本機與 CI 確定性重現並核對 `sha256`。
  - 原 `dev release` 更名為 **`dev bump`**（`[GATED]`，保留 `--dry-run` 走 `gated_allow_rules` 降級預覽），負責折疊 `.changes/` → 升版 `manifest.json` → 編譯打包並預設順手落出一份 `module.release://<mod>/<ver>.zip` → 更新 `index.json` → 清 `.changes/` → 發射 `DEV_MODULE_RELEASED_EVENT`；同步更新 `contributes/core.json`、測試、相關 Skill 與 `docs/dev/`。
- **DR-05（永久保留歷史版本）**：撤除自動滾動刪舊（`yscb/config/dev/config.project.json` `release.retention` 已為 `null/null`），GCS 採純增量 per-module 上傳、永久保留所有 `.zip`，清檔僅手動操作。
- **DR-06（階段二三子計畫切分）**：
  1. `sub_01_mod_upgrade_and_url`（`code.full`）：完成 `yscb.py` / `core` 預設 URL 切換、`dev build --release` + `dev bump` 重構、測試與模組文件／Skill 同步並驗收停手。
  2. `sub_02_pre_release_doc_audit`：2.0 發版前全倉文件最終健檢（`docs/`、根 `README.md`、`CHANGELOG.md`、各模組 `README.md`、`kdb docs check --strict`）。
  3. `sub_03_ci_merge_and_launch`：討論並建置 v2 CI + GCS WIF 管線 → `core_v2` 匯流取代 `main` → 首波 2.0 正式發版與 `https://dl.ysnaive.com/yscb/` 端到端驗收。

- [x] 確認上述 `DR-01`～`DR-06` 決策基準與三子計畫切分（`sub_01` 採 `code.full` 啟動）
