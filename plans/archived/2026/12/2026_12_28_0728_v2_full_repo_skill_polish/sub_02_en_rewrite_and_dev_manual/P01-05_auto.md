# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-28  
> **上游討論**：[../discuss_init.md](../discuss_init.md)（批次藍圖：[../batch_blueprint.md](../batch_blueprint.md)）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `agents-workflow` 全資產英文重構與雙語模板 | 將 `yscb/source/agents-workflow/assets/` 內 17 支 Skills、13 份 `references/`、6 份 `standards/`（含 `AgentsStandards.md`）、`config_guide.md`/`usage_guide.md` 與 `contributes/agents-workflow.json` inline inserts 忠實重構為英文並接入 `@{num}()`；將 10 份落檔模板拆建為 `assets/templates/{en,zh-TW}/*.tmpl.md`（共 20 檔）並確保 `en` 保底回退與 `zh-TW` 發布無誤 | DR-02, DR-03, DR-05 | P0 |
| **FR-02** | `agents-workflow-coding` 全資產英文重構與雙語模板 | 將 `yscb/source/agents-workflow-coding/assets/` 內 7 支 Skills、4 份 skill `references/`、14 份 `assets/references/`、1 份 `standards/` 與 `contributes/agents-workflow.json` inline inserts 忠實重構為英文並接入 `@{num}()`；將 13 份落檔模板拆建為 `assets/templates/{en,zh-TW}/*.tmpl.md`（共 26 檔），完整保留 `subagents` 三態與 `testing` 雙態條件編譯分支 | DR-02, DR-03, DR-05 | P0 |
| **FR-03** | `dev` 模組 `manual-yscb-dev` 下游手冊擴編 | 比照 v1 完整度於 `yscb/source/dev/assets/skills/manual-yscb-dev/` 直接以英文撰寫 1 Hub `SKILL.md` + 4 份按需 `references/`（`sdk_and_cli_contract.md`、`contributes_and_skill_packs.md` 含純 `agents-workflow` Skill 貢獻包專節、`testing_and_sandbox.md`、`acceptance_and_release.md`），並完成 `config_guide.md`/`usage_guide.md` 與 `contributes/agents-workflow.json` 英文重構 | DR-04, DR-05 | P0 |
| **FR-04** | 其餘 5 支標準模組資產英文重構 | 將 `knowledge-db`、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` 之 `assets/skills/`、`references/`、`*_guide.md` 與 `contributes/agents-workflow.json` inline inserts 全數忠實重構為英文並接入 `@{num}()`；維持 `standards-docs` 領域無關純度與 `knowledge-db` 憲法約束 | DR-02, DR-03, DR-05 | P0 |
| **FR-05** | 母倉專案組態資產英文重構 | 將 `yscb/config/agents-workflow/` 內 8 支專案 Skills（`dev-mod-{core,dev,ast,kdb,aw,aw-coding,vscode-support}`、`release-modules`）、5 份 `snippets/`（`project_role.md`、`dev_mod_routing.md`、`devcontainer_guardrails.md`、`engineering_standards.md`、`testing_guide.md`）忠實重構為英文並接入 `@{num}()`，確認 `contribute.json` 全英文無殘留 | DR-02, DR-03, DR-05 | P0 |
| **EC-01** | 巨集轉義、插槽對齊與雙語門禁相容 | 所有示範未展開巨集維持 `@{literal.begin}()...@{literal.end}()` 包覆；`AGENTS_SKILL_ROUTING` 注入片段維持純單行兩欄 GFM 表格列；`AGENTS_STANDARDS`（`engineering_standards.md`）與 `STANDARDS_TESTING_GUIDES`（`testing_guide.md`）與宿主檔 `## @{num}()` 無縫遞進不重號；`en` 與 `zh-TW` 雙語模板切換皆通過 `aw compile` 與門禁檢核 | DR-02, DR-03 | P0 |
| **EC-02** | 選配模組裁剪與無孤兒參考 | `agents-workflow` 保持零 `knowledge-db` 硬依賴；`manual-yscb-dev` 指向 `standards-docs` 保留 `has_skill="standards-docs"` 守門；所有 `references/*.md` 皆由存活技能引用，編譯零孤兒告警（0 warnings） | DR-04, DR-05 | P0 |
| **NFR-01** | 零規則流失、零工單殘留與排除邊界 | Pass 1 忠實重構零護欄／正則／旗標／路徑流失；全部資產零 `FR-XX`/`EC-XX`/`DR-XX`/`TASK-XX` 工單編號；維持 `docs/`、各模組 `README.md` 與既定 `plans/` 繁中不翻譯 | DR-02, DR-05 | P0 |

- **既有踩坑與限制備忘**：`aw compile`/`release` 讀取已安裝 `module://<mod>/` 而非 `yscb/source/`，必先批次 `dev build` + `install <mod>@build --force` 再編譯發布並還原 `yscb.config.json`；`dev_mod_routing.md` 必為純單行兩欄 GFM 列零空行；`dev` 模組 `assets/*_guide.md` 受 `DOCS_PATH_POLLUTION` 與 `DOCS_INTERNAL_TAG_POLLUTION` 硬檢核；`agents-workflow-coding` `gates.py` 維持對既有中文核對標籤（如 `已回寫`、`[測試通過]`/`[跳過/免測]`）及雙語模板之相容性。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. 本子計畫採 5 組完全互斥寫入邊界之平行工作流（`/swarm`）同步重構全倉 Agent 資產，零同檔碰撞：Slice 1（`agents-workflow`）、Slice 2（`agents-workflow-coding`）、Slice 3（`dev` 含 `manual-yscb-dev` 擴編）、Slice 4（`knowledge-db`/`gdrive-workspace`/`ast`/`vscode-support`/`gcp-support`）、Slice 5（母倉 `yscb/config/agents-workflow/`）。
  2. 共享狀態操作（`dev check --all --strict`、相關模組 `dev test`、`dev build` + `install @build --force`、`git checkout -- yscb.config.json`、`aw compile && aw release`、雙語模板回退驗證、`kdb docs check --strict`）由單一收尾口 `@gatekeeper` 序列化執行。
- **測試策略歸類**：純文檔與組態（含雙語模板與條件編譯資產回歸） → 以 `dev check --all --strict`、`dev test {agents-workflow,agents-workflow-coding,dev,knowledge-db} -j 2`（若模組既有測試對中文資產字串有硬斷言則同步對齊或驗證英文／雙語契約）、全倉 `aw compile && aw release` 0 warnings 實機編譯、雙語 `en` fallback 驗證及 `kdb docs check --strict` 驗收。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/{assets/**,contributes/agents-workflow.json}` | Modify / New | 17 Skills + 13 refs + 6 standards + guides + inline inserts 英文重構與 `@{num}()` 接入；10 模板拆建為 `assets/templates/{en,zh-TW}/`（20 檔） |
| `yscb/source/agents-workflow-coding/{assets/**,contributes/agents-workflow.json}` | Modify / New | 7 Skills + 4 skill refs + 14 `assets/references/` + 1 standard + inline inserts 英文重構與 `@{num}()` 接入；13 模板拆建為 `assets/templates/{en,zh-TW}/`（26 檔）；必要時對齊門禁雙語相容 |
| `yscb/source/dev/{assets/**,contributes/agents-workflow.json}` | Modify / New | 全新英文擴編 `manual-yscb-dev`（1 Hub `SKILL.md` + 4 `references/`）並重構 `config_guide.md`/`usage_guide.md` 與 `contributes/agents-workflow.json` |
| `yscb/source/{knowledge-db,gdrive-workspace,ast,vscode-support,gcp-support}/{assets/**,contributes/agents-workflow.json}` | Modify | 5 支標準模組 17 份異動資產檔（20 份全面盤點）英文重構與 `@{num}()` 接入，維持 `standards-docs` 純度與 GFM 路由表紀律 |
| `yscb/config/agents-workflow/{skills/**,snippets/**}` | Modify | 8 支母倉專案 Skills + 5 份 `snippets/` 忠實英文重構與 `@{num}()` 接入（`contribute.json` 驗證已全英文） |

- **ADR-01**：以「5 組互斥目錄平行重構 + 單一 Gatekeeper 串行建置／發布／驗證」取代單線串行重寫，避免多代理同時修改 `yscb.config.json` 或競爭 `agents-workflow:release` 鎖；跨槽位編號於改寫前顯式對齊 `AgentsStandards.md`（固定 `## 0.` + `## @{num}()` × 2 → `engineering_standards.md` 自動得 `## 3.`）與 `standards-testing/SKILL.md`（`## @{num}()` × 3 → `testing_guide.md` 自動得 `## 4.`）。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：本子計畫主要變更為編譯期 Agent 資產與雙語模板契約，無破壞性公開 Python SDK 簽名異動。

```text
# 雙語模板目錄契約（agents-workflow 與 agents-workflow-coding）
assets/templates/en/<name>.tmpl.md       # 必備保底語系模板
assets/templates/zh-TW/<name>.tmpl.md    # 繁體中文人類閱讀模板
# contributes/agents-workflow.json 模板 URI 維持宣告 aw.template://<name> 對應來源路徑，由 i18n.template_candidate_uris 自動依有效 BCP-47 鏈解析

# dev 模組 manual-yscb-dev 參考文檔契約（1 Hub + 4 References）
yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md
yscb/source/dev/assets/skills/manual-yscb-dev/references/sdk_and_cli_contract.md
yscb/source/dev/assets/skills/manual-yscb-dev/references/contributes_and_skill_packs.md
yscb/source/dev/assets/skills/manual-yscb-dev/references/testing_and_sandbox.md
yscb/source/dev/assets/skills/manual-yscb-dev/references/acceptance_and_release.md

# 插槽介面契約
AGENTS_SKILL_ROUTING     -> 嚴格單行兩欄 GFM 表格列 `| ... | ... |`（零空行、零標題）
AGENTS_STANDARDS         -> `## @{num}() ...` 銜接 AgentsStandards.md 編號（自動得 ## 3.）
STANDARDS_TESTING_GUIDES -> `## @{num}() ...` 銜接 standards-testing/SKILL.md 編號（自動得 ## 4.）
```

- **錯誤與例外契約**：未包覆 `@{literal.begin}()...@{literal.end}()` 之示範巨集、孤兒 `references/*.md`、非法 `@{num}` 樣式或缺少保底 `templates/en/` 模板，皆由 `aw compile` / `dev check --all --strict` 以非零錯誤或告警攔截（目標 0 errors / 0 warnings）。
- **Bottom-Up 實作順序**：① 5 組平行作者各自完成目錄重構與本地靜態自檢 → ② `@gatekeeper` 執行 `dev check --all --strict` 與受影響模組 `dev test -j 2` → ③ 批次 `dev build` + `install @build --force` 並還原 `yscb.config.json` → ④ `aw compile && aw release`、雙語 fallback 驗證與 `kdb docs check --strict`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：最大風險為大規模翻譯時意外破壞巨集語法、條件編譯分支（`subagents`/`testing`/`knowledge-db`）、GFM 表格列格式或既有測試字串斷言；防護解法為嚴守 Pass 1 忠實翻譯（先求 100% 規則無損、精修留待 `sub_03`），透過自動化腳本檢查所有 `@{literal}`/`@{if}` 配對與前導 YAML，再由 `@gatekeeper` 以真實 `dev check --all --strict`、`dev test` 與 `aw compile && aw release` 端到端驗證。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | 免更（若 `kdb docs check --strict` 指出受影響錨點則同步對齊） | 免更 | 依 `discuss_init.md` 排除邊界，`docs/` 維持繁中不翻譯，僅通過 `kdb docs check --strict` 驗證零死鏈與零過時錨點 |
| **微觀 (Docstrings / 隨包文檔)** | 各模組 `assets/*_guide.md`、`assets/skills/**`、`assets/templates/{en,zh-TW}/` | Modify / New | 全面轉為英文並接入 `@{num}()`；各模組 `README.md` 依排除邊界維持繁中 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：完成 `agents-workflow` 全資產英文重構、接入 `@{num}()` 與 20 份雙語模板建置（`en-aw`）
- [x] **TASK-02**：完成 `agents-workflow-coding` 全資產英文重構、接入 `@{num}()` 與 26 份雙語模板建置（`en-aw-coding`）
- [x] **TASK-03**：完成 `dev` 模組 `manual-yscb-dev`（1 Hub + 4 `references/`）英文擴編與指引重構（`en-dev-manual`）
- [x] **TASK-04**：完成 `knowledge-db`、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` 資產英文重構（`en-modules`）
- [x] **TASK-05**：完成母倉 `yscb/config/agents-workflow/` 8 Skills + 5 snippets 英文重構與 `P01-05_auto.md` 規格落檔（`en-config`）
- [x] **TASK-06**：由 `@gatekeeper` 完成 `dev check --all --strict`、`dev test`、批次 `@build` 熱部署、`aw compile && aw release`（含雙語 fallback 驗證）與 `kdb docs check --strict` 全綠驗收
- [x] **TASK-DOC**：確認 `kdb docs check --strict` 零誤警且全部異動資產零工單編號殘留

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 同步擴充 `agents-workflow-coding` 之 `agents_workflow_coding/gates.py` 與 `tests/test_aw_coding_gates_and_e2e.py`，補齊英文核對標籤（`[PASSED]`/`[SKIPPED/WAIVED]`、`Synced`/`Back-propagated`、`[LAUNCH AUTHORIZED]`/`[PREFLIGHT FAILED/ABORTED]`、`[ACCEPTED]`/`[REWORK REQUIRED]`、英文表頭與 `prepare_iterate_dev`），確保 `en` 與 `zh-TW` 雙語模板對等通過門禁 | 純向後相容雙語擴充，已納入驗證全綠 |
