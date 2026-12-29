---
meta:
  title: YSCB 2.0.0.0 的 SystemResultView 無法解析 JsonValue
  contentType: Troubleshooting
---

# YSCB 2.0.0.0 的 `SystemResultView` 無法解析 `JsonValue`

HawkScout 從 YSCB 1.x 升級到官方 2.0.0.0 後，`doctor` 與 `config inspect` 在回傳結果時出現 `codec_validation_failed`，使工作流無法通過編譯及發布驗收。用 Python 3.14.10 標準庫便可重現底層的 `NameError`，下面附了獨立範例。

## 環境

| 項目 | 觀測值 |
| --- | --- |
| 測試日期 | 2026-12-29 |
| 作業系統 | macOS 27.2.1（26B131），Apple Silicon `arm64` |
| Python | Homebrew Python 3.14.10，明確使用 `python3.14` |
| 發行來源 | 官方 `dl.ysnaive.com/yscb`，啟動器協議 2 |
| 模組 | `core`、`ast`、`knowledge-db`、`agents-workflow`、`agents-workflow-coding`、`vscode-support` 均登記為 `2.0.0.0` |
| 工作區 | HawkScout 的獨立 Git worktree，使用全新 v2 自舉後移植共享設定 |

[官方 core 發行索引](https://dl.ysnaive.com/yscb/core/index.json) · [重現所用的 core 2.0.0.0 發行檔](https://dl.ysnaive.com/yscb/core/2.0.0.0.zip)

## 1. 重現 YSCB CLI 錯誤

在已安裝上述模組的工作區根目錄，任選以下一條。兩條都已在同一環境重現，結束碼均為 `2`。`--cold` 讓指令直接在本機執行，便於從 daemon 的狀態獨立重現。

~~~sh
python3.14 yscb.py doctor --cold
python3.14 yscb.py config inspect agents-workflow-coding --cold --json
~~~

預期 `doctor` 回報健康檢查結果，`config inspect` 回傳模組設定與 schema。實際上，`doctor` 的完整 CLI 輸出如下。

~~~text
Error [codec_validation_failed]: Unresolvable type hint on SystemResultView: NameError: name 'JsonValue' is not defined
~~~

`config inspect` 的完整 JSON 回應如下，僅調整縮排。

~~~json
{
  "ok": false,
  "value": null,
  "error": {
    "code": "codec_validation_failed",
    "message": "Unresolvable type hint on SystemResultView: NameError: name 'JsonValue' is not defined",
    "remediation": null,
    "source_task": "core.config.inspect"
  },
  "event_diagnostics": [],
  "teardown_diagnostics": [],
  "executed_hot": false
}
~~~

要縮小到只裝 core，可以在全新的暫存目錄用官方協議 2 的啟動器執行 `init`，確認裝到 `core 2.0.0.0` 後跑同一條 `doctor --cold`。這是待上游確認的縮小範圍，已驗證的 CLI 環境是表列的六個模組。

## 2. 僅用 Python 標準庫重現型別解析錯誤

把以下程式存成 `repro_jsonvalue.py`，以 `python3.14 repro_jsonvalue.py` 執行。已在 Python 3.14.10 驗證最後一行會拋出 `NameError: name 'JsonValue' is not defined`。範例用兩個記憶體模組模擬「定義遞迴別名」與「只匯入外層別名」的分隔。

~~~python
from sys import modules
from types import ModuleType
from typing import get_type_hints

kinds = ModuleType("yscb_bug_types")
modules[kinds.__name__] = kinds
exec(
    'from typing import Mapping, Sequence\n'
    'JsonValue = str | Sequence["JsonValue"] | Mapping[str, "JsonValue"]\n'
    'JsonObject = Mapping[str, JsonValue]\n',
    kinds.__dict__,
)

view = ModuleType("yscb_bug_view")
modules[view.__name__] = view
exec(
    'from __future__ import annotations\n'
    'from yscb_bug_types import JsonObject\n'
    'class SystemResultView:\n'
    '    data: JsonObject\n',
    view.__dict__,
)
print(get_type_hints(view.SystemResultView, include_extras=True))
~~~

在官方發行檔裡，`core/foundation/primitives.py:47–48` 定義遞迴的 `JsonValue` 與包住它的 `JsonObject`。`core/surface/bootstrap/system_contracts.py:425–430` 的 `SystemResultView.data` 使用 `JsonObject`，`core/foundation/codec.py:827–834` 呼叫 `get_type_hints(..., include_extras=True)` 並包裝解析異常。這三處可作為排查入口。

在最小範例中，讓使用方同時匯入 `JsonValue` 後，`get_type_hints` 能回傳。這項對照只驗證別名的查找範圍，YSCB 端的修正需再以實際 CLI 驗證。 [官方 core 原始碼發行檔](https://dl.ysnaive.com/yscb/core/2.0.0.0.zip)

## 3. 受影響的驗收

| 驗收項目 | 實際結果 |
| --- | --- |
| Core 健康與組態 | `doctor`、`status`、`daemon status`、`env check --deep`、`uri check`、`contributes check --strict`、`gitignore status`、`config inspect agents-workflow-coding` 均報同一個 `SystemResultView` 錯誤。 |
| 工作流編譯與發布 | Codex、Antigravity、Claude 三個目標的編譯各回報同樣五個錯誤，零警告。發布預覽遭阻擋。 |
| 語法索引 | `ast sync` 回傳型別錯誤，隨後的 `ast status` 仍顯示 977 個檔案已建立索引，待更新數為零。 |
| 文件嚴格驗收 | `kdb docs check --strict` 回報 AST 追趕同步失敗，改用當時的索引繼續檢查。另有四筆 D4 成員引用診斷，詳見下方。 |
| 安裝結果 | 模組批次安裝回傳同一型別錯誤與工作區漂移提示。檢查鎖檔與磁碟後，確認六個模組均已登記並落盤。 |

發布預覽的完整診斷如下。組態 schema 無法取得後，編譯器也回報三個內建技能的 Frontmatter 診斷。

~~~text
[Dry-Run] Release blocked (5 error(s)):
  - [ERROR] Installed module 'agents-workflow-coding' has no Config Schema for 'agents-workflow-coding:testing'.
  - [ERROR] Installed module 'agents-workflow-coding' has no Config Schema for 'agents-workflow-coding:subagents'.
  - [ERROR] Skill 'standards-testing' invalid Post-Stage-2 YAML frontmatter: Missing or unclosed YAML frontmatter '---' delimiters.
  - [ERROR] Skill 'test-audit' invalid Post-Stage-2 YAML frontmatter: Missing or unclosed YAML frontmatter '---' delimiters.
  - [ERROR] Skill 'workflow-code-perf-loop' invalid Post-Stage-2 YAML frontmatter: Missing or unclosed YAML frontmatter '---' delimiters.
~~~

文件檢查的完整診斷如下。四筆 D4 指到的欄位或方法仍可在專案原始碼找到，與這次 core 錯誤的因果關係待確認，可在 core 修正後再重跑比對。

~~~text
[knowledge-db] 文檔一致性檢核 (gen=11, 已檢核託管文檔=27, 未託管略過=7, errors=4, warns=0)
  [WARN] AST catch-up sync failed (Unresolvable type hint on SystemResultView: NameError: name 'JsonValue' is not defined); doc checks ran against existing AST gen=11. Run 'python yscb.py ast sync' to refresh symbol graph.
  [ERROR] docs/auth/README.md:L162 (D4_STALE_MEMBER_REF) source_paths 綁定型別 'LiveSession' 下已不存在成員 'changeIdentity'
    Hint: 若該成員已更名或遷移，請同步更新文檔正文描述。
  [ERROR] docs/auth/README.md:L163 (D4_STALE_MEMBER_REF) source_paths 綁定型別 'LiveSession' 下已不存在成員 'request'
    Hint: 若該成員已更名或遷移，請同步更新文檔正文描述。
  [ERROR] docs/pit-scouting/dual-quality-and-pit-map.md:L37 (D4_STALE_MEMBER_REF) source_paths 綁定型別 'PitEntry' 下已不存在成員 'entry_id'
    Hint: 若該成員已更名或遷移，請同步更新文檔正文描述。
  [ERROR] docs/sandbox/season-data.md:L89 (D4_STALE_MEMBER_REF) source_paths 綁定型別 'SandboxAccountBackend' 下已不存在成員 'actAs'
    Hint: 若該成員已更名或遷移，請同步更新文檔正文描述。
~~~

同次專案驗收中，`pnpm lint`、`pnpm typecheck` 與 `pnpm test` 均通過，共 121 個測試檔、3,721 項測試。IDE 擴充同步、待辦及路線圖清冊也能查詢。

## 修正版的確認方式

先重跑 `doctor --cold` 與 `config inspect agents-workflow-coding --cold --json`，確認兩條指令能回傳各自的結果。接著重跑 `env check --deep`、`ast sync`、各目標的 `aw compile`、`aw release --dry-run` 和 `kdb docs check --strict`。若四筆 D4 仍可重現，將它們留作獨立問題追查。
