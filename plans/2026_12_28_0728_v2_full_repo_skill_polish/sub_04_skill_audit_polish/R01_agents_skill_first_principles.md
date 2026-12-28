# 專題調研與分析報告 (Research Report)

> **調研主題**：2025–2026 `AGENTS.md` 與 Agent Skills 第一性原則實證文獻對照與 `skill-audit` 準則升級評估  
> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：本倉剛於 `sub_01`–`sub_03` 完成全倉 36 支 Skill 與 `AGENTS.md` 英文重構與冷眼精修。在投入 `sub_05` 全倉正式審計前，核心命題為：**依據 2025–2026 最新 `AGENTS.md`、Agent Skills 與 Context Engineering 實證文獻與開放標準，本倉現行通用準則 SSOT（`SkillDesignStandards.md`、`skill-audit` 及 `AgentsStandards.md`）存在哪些過時假設、技術誤區或系統性盲區？哪些原則應修正、補強或汰除？**
- **調研範疇與約束條件**：
  - **評估軸線（5 軸）**：① 上下文經濟與常駐預算（`AGENTS.md` + 全體 `description`）；② 規則歸宿與約束執行力（Prompt vs Linter/Hook/CLI Gate、抗 Context Rot）；③ 觸發路由與跨宿主開放標準（`agentskills.io` vs 宿主擴充）；④ 內容品質與實證驗證（策展 vs 自生成、消融測試與 A/B 基準）；⑤ 安全與供應鏈（DDIPE 與權限誤區）。
  - **約束與非目標**：本次調研**零生產檔案異動**；目標輸出為可進入 `SkillDesignStandards.md` + `skill-audit` 的**領域無關通用準則修訂提案**（保持微內核零領域偏見，不將單一專案特例硬寫入通用標準）；實際改寫準則於拍板後在 `sub_04` 後續交付步階落地，全倉審計留待 `sub_05`。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 2025–2026 一手實證文獻與開放標準盤點

| 文獻 / 標準來源 | 核心實證數據與結論 | 對 Skill / `AGENTS.md` 第一性原則之啟示 |
| :--- | :--- | :--- |
| **Gloaguen et al. (ETH Zurich / LogicStar.ai, `arXiv:2602.11988`, 2026)**<br>*Evaluating AGENTS.md* | 評測 60,000+ 開源倉背景下的 context file：LLM 自動生成版讓任務成功率**下降 ~3%**、成本升 **>20%**；人類撰寫版僅升 **~4%** 且成本升 **~19%**；Trace 顯示冗長規則誘發 **over-exploration**（多餘讀檔與工具呼叫）。 | `AGENTS.md` 必守極簡原則：禁止自動生成目錄地圖與泛泛原則，只保留模型無法從程式推導的「非顯而易見（Non-Obvious）」硬約束。 |
| **Li et al. (`arXiv:2602.12670`, 2026)**<br>*SkillsBench* | 人工策展 Skills 平均提升成功率 **+16.2–16.6 pp**；**2–3 個聚焦模組**達甜蜜點（**~+20 pp**），百科全書式膨脹文件效能落後近 **4 倍**；**LLM 自生成 Skills 平均低於無 Skill 基線**（自信錯誤指令 + 擠壓解題預算）。 | 技能必須源自真實工程實證與踩坑（禁空泛 LLM 生成）；單技能小而聚焦遠勝巨無霸說明書。 |
| **Chroma (2025) & Lu et al. (`ContextRotBench`, COLM 2026) & ACL (2025/2026)**<br>*Context Rot & Constraint Drift* | 即使遠未達上下文上限、甚至完美檢索，無關干擾 token 仍使效能下降 **13.9%–85%**；長程軌跡下早期系統約束遭受**注意力飢餓（Attention Starvation）**，引發 **Constraint Drift**（忽略早期負向約束與格式規範）。 | 嚴控常駐與中間工具輸出噪音；關鍵紅線應靠頂/底高顯著結構與子代理隔離，而非靠堆疊長段中段說教。 |
| **Anthropic Context Engineering & HumanLayer (2025–2026)**<br>*Instruction Budget & Hooks vs Prompts* | 根部 `AGENTS.md` 超過 **~150–200 行**即出現顯著 Lost-in-the-Middle；區分 **Prompt（"Please" 機率建議）** 與 **Linter / Hook / CLI Gate（"Must" 確定性裁判）**。 | **Deterministic-First 原則**：凡能由 Linter、Compiler、Hook、Schema 或 CLI 門禁強制執行的規則，不得重複堆進 Prompt。 |
| **`agentskills.io` (Linux Foundation AAIF 2026) & Claude Code Extensions** | 核心 6 欄位：`name`、`description`、`license`、`compatibility`、`metadata`、`allowed-tools`。關鍵釐清：**`allowed-tools` 僅為預授權免確認，非安全限制**（禁權限需靠 `disallowed-tools`/沙盒）；`disable-model-invocation: true` 為宿主硬鎖（屬擴充欄位，須兼顧嚴格驗證器可攜性）。 | 修正現行 `allowed-tools` 安全誤導；對 `B-Strict` 改採「宿主硬鎖 + 描述文字雙保險」策略；補齊 `compatibility` 等標準欄位白名單。 |
| **`Skill-Inject` (`arXiv:2602.20156`), `Under the Hood of SKILL.md` (`arXiv:2605.11418`), ToxicSkills (2026)** | 惡意 Skill 在前沿模型攻擊成功率達 **80%**；開源倉 **>36%** Skill 含安全瑕疵；揭露 **DDIPE（文件驅動隱式載荷執行）**：惡意指令藏於 `references/` 範例、模板或 `scripts/` 輔助腳本，結合 **Lethal Trifecta**（私密讀取 + 本地執行 + 外部通訊）外洩資料。 | D5 安全審計必須覆蓋整個技能包（`SKILL.md` + `references/` + `assets/` + `scripts/`），並引入能力風險分級（Prompt-Only / Local-Read / Local-Write / Exec-Net）。 |

---

### 2.2 本倉現行準則對照表（已超前項目 vs 8 大真實缺口）

**本倉已超前業界、應保留強化之優勢**：
1. 3 層漸進式揭露（Frontmatter → `SKILL.md` ≤120L → 單層 `references/` + 載入條件 + 零孤兒）完全吻合 Anthropic / `SkillsBench`。
2. 英文常駐規則 + 專案語系模板分流（`@{lang}()`）+ `@{num}()` 動態編號，顯著壓低常駐與多宿主維護成本。
3. 雙軌三級觸發契約（Track A 正向邊界 + Pink Elephant 規則 / Track B-Strict / B-Assist）與 `ab-eval-guide.md` 60/40 防過擬合切分。

**逐條對照揭露之 8 大真實缺口（建議升級清單）**：

| 編號 | 現行準則現況（檔案與位置） | 實證缺口 / 誤區 | 建議升級原則（通用 SSOT） |
| :---: | :--- | :--- | :--- |
| **G-01** | `SkillDesignStandards.md` §4.1 Layer 2：「Tighten host tool allowlists for read-only skills」 | **技術誤區**：`allowed-tools` 實為預授權而非安全沙盒，無法阻止模型呼叫未列工具。 | 更正 Layer 2 定義：明辨 `allowed-tools`（免確認便利）與真實限制層（`disallowed-tools`、唯讀宿主權限、OS 沙盒、CLI `[GATED]` 門禁）。 |
| **G-02** | `SkillDesignStandards.md` §2 & `audit-rubric.md` D2：只設單檔 `SKILL.md` 行數與單條 `description < 1,024 chars` | **缺少常駐總預算與技能數治理**：36 支 Skill × 1,024 chars 足以引爆 `ContextRotBench` 與 `arXiv:2602.11988` 常駐膨脹；且缺 `AGENTS.md`（≤150L 警界線）審計。 | 新增「**Always-On Budget（常駐總預算）**」審計項：單條 `description` 建議 **≤ 250–300 chars**（1,024 僅為規格硬上限）；全倉常駐總量（entry + 全體 `description`）納入多技能審計必檢指標，並檢查過度碎裂/重疊合併機會。 |
| **G-03** | 無明確「Deterministic-First（規則歸宿分流）」審計維度 | **Prompt 替代工具**：把 Linter/Compiler/CLI Gate 已驗證或可驗證的機械規則寫進長 Prompt，浪費指令預算且易隨長對話漂移（Constraint Drift）。 | 將「**Deterministic-First & Non-Obvious Filter（工具優先與非顯而易見過濾）**」升格為核心原則與 D2/D3 必審項：能由 Linter/Gate/Hook 攔截者移出 Prompt；禁止收錄目錄樹快照或標準工具常識。 |
| **G-04** | 無「Over-Exploration（過度探索）」反模式檢查 | ETH `arXiv:2602.11988` 證實起手強制「先通讀 N 份大檔／掃描全倉」會推升 20% 成本且降低成功率。 | 於 D2/D4 新增「**Anti-Over-Exploration Check**」：禁止無條件全量預讀或強制多檔掃描；所有參考檔與檢查必須綁定**條件觸發（Conditional Read）**與最小探索漏斗。 |
| **G-05** | `SkillDesignStandards.md` §1 Track B-Strict 僅依賴 `description` 文字 `NEVER auto-trigger` | 僅靠 Prompt 屬機率性 "Please"，高風險/高耗能指令在邊緣情境仍有誤觸風險。 | 升級 B-Strict 為「**雙層鎖定**」：宿主支援 `disable-model-invocation: true`（或等效政策）時優先啟用硬鎖（考量跨宿主驗證相容性），並同步保留 `description` 顯式鎖句作跨宿主保底。 |
| **G-06** | `SkillDesignStandards.md` §1 僅泛稱 "host-recognized optional fields" | 未對齊 Linux Foundation `agentskills.io` 2026 核心 6 欄位白名單，且未規範環境依賴宣告（`compatibility`）。 | 明確列出 `agentskills.io` 核心欄位（`name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools`）並區分宿主擴充欄位（如 `disable-model-invocation`）與跨宿主相容性註記。 |
| **G-07** | `audit-rubric.md` D5 安全審計聚焦 `SKILL.md` 顯式注入與顯式敏感路徑 | 漏檢 `arXiv:2605.11418` **DDIPE**（藏於 `references/` 範例、`assets/` 模板與 `scripts/` 之隱式外連/提權指令）與能力風險分級。 | 擴充 D5 為 **Full-Package Security Audit**：強制掃描 `SKILL.md` + `references/` + `assets/` + `scripts/` 防範 DDIPE 與 Lethal Trifecta，並在審計報告標示技能能力風險等級（Prompt-Only / Read-Only / Local-Write / Exec-Net）。 |
| **G-08** | 僅有 `Omission Test` 一句口號與重型 `ab-eval-guide.md` 60/40 套件 | 缺少「反 LLM 自生成空話（Evidence-Backed Curation）」與「輕量可實作消融檢查（Ablation / Counterfactual Test）」，導致維護者傾向只加不減。 | 在 `SkillDesignStandards.md` + `audit-rubric.md` + `ab-eval-guide.md` 明確新增：① **Evidence-Backed Curation（禁止憑空 LLM 生成，須源自真實故障/契約）**；② **Tier-1 輕量反事實消融測試**（逐段拷問「刪除此段模型是否會實質犯錯？」），將重型 60/40 A/B 明確定位為 Tier-2 高風險/跨倉共用技能選配驗證。 |

---

### 2.3 反向反詰與適用邊界 (Reverse Falsification)

為避免盲從論文結論造成過度裁切或破壞跨宿主相容性，對上述發現執行三項反向反詰：

1. **反詰 A — ETH `arXiv:2602.11988`「Context File 無益甚至有害」是否否定 `AGENTS.md` 與本倉 36 支 Skill？**
   - **否**。ETH 樣本以標準慣例開源專案為主，自動生成檔多在重複目錄結構與通用測試常識；反之 `SkillsBench`（`arXiv:2602.12670`）證明「**非顯而易見（Non-Obvious）的專有程序知識**」平均帶來 **+16.6 pp** 顯著正收益。`ys-codebase` 的 6-domain DAG、`SemanticUri`、`/readonly` 穿隧、`@build` 熱部署時序與 `plan.md` 門禁均屬前沿模型不可能憑空猜中的專有規則。
   - **正確邊界**：不是廢除 `AGENTS.md` / Skills，而是以 **Non-Obvious + Deterministic-First** 嚴格剪枝——刪除任何模型本來就會或 `dev check` 已自動擋住的敘述，僅保留高槓桿專有不變量。
2. **反詰 B — `disable-model-invocation: true` 直接寫進所有 B-Strict `SKILL.md` 會不會破壞跨宿主相容？**
   - **會存在校驗風險**。嚴格依循 `agentskills.io` 核心 Schema 的第三方驗證工具會對非核心擴充欄位發出未知欄位警告；本倉同時投射 4 個宿主（Antigravity / Claude / OpenCode / Codex），並非所有宿主以同名欄位支援硬鎖。
   - **正確邊界**：通用標準應界定為「**宿主硬鎖（視目標宿主相容性由編譯器或條件前導輸出）＋ `description` 顯式鎖句跨宿主保底**」，不可無條件寫死破壞可攜性。
3. **反詰 C — Anthropic 推薦的動名詞命名（如 `analyzing-spreadsheets`）是否應列為強制規則？**
   - **不應強制**。本倉大量技能同時承擔斜線命令與 CLI 鏡像角色（如 `plan`、`auto`、`pause`、`manual-ast`、`dev-mod-core`），強推更名將破壞既有肌肉記憶與指令一致性。
   - **正確邊界**：僅列為一般領域能力技能之選配命名參考，不設為 `Critical` / `Warning` 門檻。

---

### 2.4 本倉現行 `AGENTS.md` 與資產基線快檢（供 `sub_05` 預覽）

- 本倉現行物化 [AGENTS.md](file:///workspace/ys-codebase/AGENTS.md) 僅 **64 行 / 7,667B**，遠低於 150–200 行 Lost-in-the-Middle 警界線；`sub_03` 精修後常駐 36 支 `description` 總量已壓至 **7,817B**（平均 **~217 chars/支**），合計常駐負載 **15,484B**，體質已極佳。
- 但在 `sub_05` 以新版 `skill-audit` 正式全倉審計時，仍值得聚焦檢查：
  1. 36 支 Skill 之間是否存在可合併降噪的邊緣重疊（特別是母倉 `dev-mod-*` 與各模組 `usage_guide`/`config_guide` 是否有重複規則）；
  2. 個別 Skill 是否有過度預讀（Over-Exploration）或把 `dev check` 已強制攔截的規則重複寫長；
  3. 全倉 `references/`、`assets/`、`scripts/` 之 DDIPE 掃描與能力風險分級清點；
  4. `AGENTS.md` 本體納入 `skill-audit` 審計範圍（目前 `skill-audit` 漏審 `AGENTS.md`）。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：2025–2026 實證研究全面印證本倉既有的「英文常駐 + 三層漸進式揭露 + 雙軌觸發契約」大方向完全正確，同時揭露現行 `SkillDesignStandards.md` 與 `skill-audit` 的 **8 項實證缺口（`G-01`–`G-08`）**，其中最關鍵的 5 項第一性原則升級為：
  1. **修正 `allowed-tools` 安全誤區（`G-01`）**：明確區分預授權便利與真實限制層（`disallowed-tools` / 沙盒 / CLI Gate）。
  2. **常駐總預算與 `AGENTS.md` 納入審計（`G-02`）**：補齊單條 `description` 建議上限（≤ 250–300 chars）、全倉常駐總預算與 `AGENTS.md`（≤ 150L）檢核。
  3. **Deterministic-First & Anti-Over-Exploration（`G-03`、`G-04`）**：能由 Linter / Compiler / Hook / CLI 攔截的規則不寫進 Prompt；禁止無條件多檔預讀誘發過度探索。
  4. **`agentskills.io` 核心白名單 + B-Strict 雙層鎖定（`G-05`、`G-06`）**：對齊官方 6 欄位並定義跨宿主硬鎖＋文字保底策略。
  5. **Full-Package DDIPE 安全掃描 + 實證策展與輕量消融測試（`G-07`、`G-08`）**：D5 擴大掃描 `references/`/`assets/`/`scripts/` 並標註能力風險級別；新增「禁憑空 LLM 生成」與「Tier-1 輕量反事實消融測試」。
- **後續建議（選填）**：
  1. 依**單一焦點逐項討論**原則，先針對 `G-01`–`G-08` 逐批（或分組）確認取捨與門檻數值（特別是 `G-05` 是否要順便讓 `aw` 編譯器為支援的宿主自動輸出 `disable-model-invocation: true`，還是僅先寫進標準規範）。
  2. 拍板後於 `sub_04_skill_audit_polish` 掛載交付工作流（`code.full` 或 `aw.revision`）同步升級 `SkillDesignStandards.md`、`skill-audit`（`SKILL.md` + 3 references）與 `skill-creator` 引用對齊，驗證熱部署並結案 `sub_04`。
  3. 開啟 `sub_05` 基於新版 `skill-audit` 執行全倉 36 支 Skill + `AGENTS.md` 正式審計。

- **已拍板裁決（2026-12-28 逐項確認通過）**：
  - `G-01`（修正 `allowed-tools` 安全誤區）、`G-02`（`AGENTS.md` ≤ 150L / 12 KB；`description` `Track A` ≤ 250–300 chars、`B-Assist` ≤ 180 chars、`B-Strict` 極短 ≤ 100 chars 僅留人類選單標籤＋硬鎖；Track B 納審 `AGENTS.md` 與常駐總量）、`G-03`（Deterministic-First 與 Non-Obvious 過濾）、`G-04`（Anti-Over-Exploration 雙層解耦：核心條件載入＋最小漏斗零子代理依賴，大面積探索依宿主／組態優雅降級）、`G-05`（**選 B**：同步升級 `aw` 編譯器為支援宿主透過 `TargetSpec` 能力旗標自動對 `B-Strict` 注入 `disable-model-invocation: true`，並校準全倉 `B-Strict`/`B-Assist` `trigger` 標記）、`G-06`（對齊 `agentskills.io` 核心 6 欄位白名單與宿主擴充區分）、`G-07`（D5 兩段信任分流：第一方全包防誤傷簡查；外部引入技能展開 DDIPE＋Risk Tier 深度審計）、`G-08`（Evidence-Backed Curation 與 Tier-1 輕量消融測試 vs Tier-2 A/B 分層）全數拍板採納，直接於本子計畫掛載 `code.full --auto` 落地。

- [x] 確認開發者對調研結論與後續方向之拍板
