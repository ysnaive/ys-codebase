# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-28  
> **上游討論**：[discuss_init.md](./discuss_init.md)、[R01_agents_skill_first_principles.md](./R01_agents_skill_first_principles.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `TargetSpec` 能力旗標與 `B-Strict` 自動硬鎖投影 | `TargetSpec` 新增 `supports_disable_model_invocation: bool = False`（`antigravity`、`claude` 設為 `true`；`opencode`、`codex` 設為 `false`）；當技能 `trigger == "explicit"` 且該 `skills_dir` 群組中**所有**目標皆 `supports_disable_model_invocation=True` 時，編譯器於物化 `SKILL.md` frontmatter 自動無損注入 `disable-model-invocation: true`（已存在則冪等跳過）；`releaser` 指紋納入 `SkillSpec.trigger` 與 `TargetSpec.supports_disable_model_invocation` | DR-01, G-05 | P0 |
| **FR-02** | 全倉 `B-Strict` vs `B-Assist` `trigger` 校準 | 保留真正 `B-Strict` 技能（`auto`, `skill-audit`, `code-audit`, `test-audit`, `release-modules`）為 `"explicit"`；將允許自然語言明確委派之 `B-Assist` 技能（`pause`, `continue`, `context-init`, `queue`, `how-to-yscb`, `how-to-config-yscb`, `blind-subagent`, `skill-creator`）校準為 `"hybrid"`，避免誤加 `disable-model-invocation: true` | G-05 | P0 |
| **FR-03** | 通用準則 SSOT（`SkillDesignStandards.md` + `YscbSkillDesignToolStandards.md`）第一性原則升級 | 全面落地 `G-01`～`G-08`：修正 `allowed-tools` 安全誤區；新增 Always-On 常駐總預算（`AGENTS.md` ≤150L/12KB、`Track A` ≤250–300 chars、`B-Assist` ≤180 chars、`B-Strict` 極短 ≤100 chars）；新增 Deterministic-First、Non-Obvious Filter 與雙層解耦 Anti-Over-Exploration（零子代理硬依賴）；對齊 `agentskills.io` 核心 6 欄位與宿主擴充區分；D5 兩段信任分流（第一方防誤傷簡查 vs 外部技能 DDIPE＋Risk Tier）；新增 Evidence-Backed Curation 與 Tier-1 消融／Tier-2 A/B 分層驗證 | DR-02, G-01..G-08 | P0 |
| **FR-04** | `skill-audit` 全套手冊升級（`SKILL.md` + 3 `references/`）與 `skill-creator` 對齊 | 升級 `skill-audit/{SKILL.md,references/{audit-rubric,refactoring-patterns,ab-eval-guide}.md}` 以 1:1 映射新版 `SkillDesignStandards.md`（Track B 納審 `AGENTS.md` + 常駐總量 + 同域合併評估、`B-Strict` ≤100 chars 精簡重寫範式、Tier-1 輕量反事實消融檢核、D5 雙段信任分流）；同步對齊 `skill-creator/SKILL.md` 實證策展、消融自檢與 `trigger: explicit` 硬鎖說明 | DR-02, DR-03 | P0 |
| **EC-01** | 共享 `skills_dir` 跨宿主保守相容 | 當同一個實體 `skills_dir` 同時被支援者（`antigravity`）與不支援者（`codex`）共享時，採保守策略**不注入** `disable-model-invocation: true`（避免嚴格校驗器報警），同時保留 `description` 顯式鎖句作跨宿主保底；獨立 `skills_dir`（如 `claude` `.claude/skills` vs `codex` `.agents/skills`）各自依能力投影 | G-05, G-06 | P0 |
| **NFR-01** | 零領域偏見、零告警編譯與向後相容 | 維持 `agents-workflow` 零 `knowledge-db` 硬依賴、零 `pathlib`/`os.path`/`os.environ` 匯入、`dev check --all --strict` 10/10 0 warns、`aw compile && aw release` 0 warnings、既有 `TargetSpec` JSON 無該欄位時預設 `False` 100% 向下相容 | DR-02 | P0 |

- **既有踩坑與限制備忘**：`dev-mod-aw` 規定凡改動 `yscb/source/agents-workflow/` 源碼或 `assets/` 必須先 `dev build` + `install agents-workflow@build --force` 再執行 `aw compile && aw release`；`assets/` 中示範巨集必包 `@{literal.begin}()...@{literal.end}()`；`releaser.py` `_compute_meta_fingerprint` 須同步納入 `SkillSpec.trigger` 與 `TargetSpec.supports_disable_model_invocation`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：`sdk.py::TargetSpec` 宣告宿主能力開關 → `compiler.py::_merge_donor_overlay` 與 `_compile_all_tiers` 讀取目標能力並在 `rewrite_frontmatter_name` 後對 `trigger == "explicit"` 且全組支援之技能呼叫 `frontmatter.py::upsert_frontmatter_bool` 注入 `disable-model-invocation: true` → `releaser.py::_compute_meta_fingerprint` 將 `trigger` 與 `supports_disable_model_invocation` 納入雜湊確保短迴路精準失效。
- **測試策略歸類**：功能擴充 + 準則資產升級 → 擴充既有 `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py`（`upsert_frontmatter_bool` 單元與冪等測試）及 `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py`（多宿主差異投影、`claude` vs `codex` 獨立目錄、`antigravity+codex` 共享目錄保守策略、`hybrid`/`passive` 不注入、與指紋失效測試），並執行 `dev test agents-workflow -j 2` 全量回歸。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/sdk.py` | Modify | `TargetSpec` 新增 `supports_disable_model_invocation: bool = False` |
| `yscb/source/agents-workflow/agents_workflow/frontmatter.py` | Modify | 新增無損冪等 `upsert_frontmatter_bool(text, key, value)` |
| `yscb/source/agents-workflow/agents_workflow/compiler.py` | Modify | `_merge_donor_overlay` 保留能力開關；`_compile_all_tiers` 對 `trigger == "explicit"` 且整組支援之目標注入 `disable-model-invocation: true` |
| `yscb/source/agents-workflow/agents_workflow/releaser.py` | Modify | `_compute_meta_fingerprint` 納入 `SkillSpec.trigger` 與 `TargetSpec.supports_disable_model_invocation` |
| `yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | `antigravity`/`claude` 啟用 `supports_disable_model_invocation: true`；校準 8 支 `B-Assist` 技能為 `"trigger": "hybrid"` |
| `yscb/source/agents-workflow/assets/standards/{SkillDesignStandards,YscbSkillDesignToolStandards}.md` | Modify | 落地 `G-01`–`G-08` 第一性原則與 `supports_disable_model_invocation` 編譯投影契約 |
| `yscb/source/agents-workflow/assets/skills/skill-audit/{SKILL.md,references/{audit-rubric,refactoring-patterns,ab-eval-guide}.md}` | Modify | 全面升級 5 維度審計量表、重構範式、Tier-1 消融／Tier-2 A/B 與雙段安全信任分流 |
| `yscb/source/agents-workflow/assets/skills/skill-creator/SKILL.md` | Modify | 同步對齊 Evidence-Backed Curation、`trigger: explicit` 硬鎖與 Tier-1 消融自檢 |
| `yscb/source/agents-workflow/tests/{test_foundation_and_markdown,test_compiler_and_releaser}.py` | Modify | 補齊 `upsert_frontmatter_bool`、跨宿主 `disable-model-invocation` 差異投影、共享目錄保守行為與指紋失效測試 |
| `docs/agents-workflow/{compiler,spec,reference}.md` | Modify | 同步記錄 `TargetSpec.supports_disable_model_invocation`、`B-Strict` 自動注入與指紋涵蓋項 |

- **ADR-01**：採用宣告式 `TargetSpec.supports_disable_model_invocation`（預設 `False`）而非硬編碼宿主 ID，確保零領域／宿主硬編碼偏見，且多宿主共享同一 `skills_dir` 時採 `all(...)` 保守交集，避免破壞未支援宿主之嚴格 Schema 驗證。

---

## 3. 介面與例外契約規格 (P03)

```python
@dataclass(frozen=True, slots=True)
class TargetSpec:
    description: str = ""
    dialect: str = ""
    skills_dir: Optional[SemanticUri] = None
    supports_disable_model_invocation: bool = False
    entries: Annotated[tuple[EntryProjectionSpec, ...], ContribField(merge=MergeStrategy.REPLACE)] = ()

def upsert_frontmatter_bool(text: str, key: str, value: bool) -> str: ...
```

- **錯誤與例外契約**：`upsert_frontmatter_bool` 遇非法或未閉合 frontmatter 沿用 `parse_frontmatter` 拋 `ValueError`；`key` 已存在時原樣回傳（冪等不覆寫作者顯式值）；`TargetSpec` 缺漏該欄位時自動預設 `False`。
- **Bottom-Up 實作順序**：`sdk.py` → `frontmatter.py` → `compiler.py` & `releaser.py` → `contributes/agents-workflow.json` → `SkillDesignStandards.md` / `YscbSkillDesignToolStandards.md` / `skill-audit/**` / `skill-creator/SKILL.md` → 單元／整合測試 → `docs/agents-workflow/` 同步。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：風險為「對 `B-Assist` 誤加 `disable-model-invocation: true` 導致自然語言委派失效」與「多宿主共享 `.agents/skills` 時寫入擴充欄位破壞 `codex`」。對策：逐一校準 8 支 `B-Assist` 技能為 `"hybrid"`（僅 5 支真正 `B-Strict` 維持 `"explicit"`），且共享 `skills_dir` 採 `all(t.supports_disable_model_invocation)` 保守策略。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/agents-workflow/{compiler,spec,reference}.md` | Modify | 補充 `TargetSpec.supports_disable_model_invocation` 欄位、`B-Strict` 自動硬鎖注入與指紋納入項 |
| **微觀 (Docstrings)** | `sdk.py`, `frontmatter.py`, `compiler.py`, `releaser.py` | Modify | 補齊 `TargetSpec` 欄位與 `upsert_frontmatter_bool` 契約 Docstring（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `TargetSpec.supports_disable_model_invocation`、`frontmatter.upsert_frontmatter_bool`、`compiler.py` 條件注入、`releaser.py` 指紋升級與 `contributes/agents-workflow.json` `trigger` 校準
- [x] **TASK-02**：全面升級 `SkillDesignStandards.md`、`YscbSkillDesignToolStandards.md`、`skill-audit` 全套 4 檔與 `skill-creator/SKILL.md` 落地 `G-01`–`G-08`
- [x] **TASK-03**：於 `test_foundation_and_markdown.py` 與 `test_compiler_and_releaser.py` 補齊單元與跨宿主投影回歸測試並全量跑綠
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings 與 `docs/agents-workflow/{compiler,spec,reference}.md`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| - | Minor | 無偏差 | - |
