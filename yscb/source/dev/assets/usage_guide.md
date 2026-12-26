### `dev` — 模組骨架、靜態合規檢查、沙盒測試與發布工具鏈

- **骨架與靜態治理**：
  - `@{task}("dev.create") <name> [--desc "..."]` — 於 `module.source://<name>/` 建立標準 Core 2.0 模組骨架。
  - `@{task}("dev.check") [<module> | --all] [--strict] [--static-only]` — 驗證 Manifest v2、SDK 邊界、宿主隔離、Contributes Schema 與契約可編譯性。
- **建置、沙盒測試與熱部署**：
  - `@{task}("dev.build") [<module> | --all] [--no-check] [--no-clean]` — 編譯三契約並產出確定性 `<ver>.build.zip`（搭配 `@{task}("core.install") <module>@build --force` 熱部署）。
  - `@{task}("dev.test") [<module> | --all] [-k <expr>] [--e2e|--stress|--perf|--manual|--full|--all-scopes] [--no-build] [--no-check]` — 於閉包隔離沙盒執行測試（預設 `Logical + Contract`，強制 `-W error::ResourceWarning`）。
- **變更集、Manifest 穿隧與發布**：
  - `@{task}("dev.change.add")` / `@{task}("dev.change.list")`、`@{task}("dev.manifest.show")` / `@{task}("dev.manifest.set")` / `@{task}("dev.manifest.dep")` / `@{task}("dev.manifest.pip")`、`@{task}("dev.release_check")`（`[GATED]` 發布：`@{task}("dev.release")`、`@{task}("dev.change.clear")`、`@{task}("dev.index_patch")`；附 `--dry-run` 可免權杖預覽）。
