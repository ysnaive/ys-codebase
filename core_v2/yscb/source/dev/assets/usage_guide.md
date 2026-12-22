### `dev` — 模組骨架、靜態合規檢查、沙盒測試與發布工具鏈

- **骨架與靜態治理**：
  - `@{task}("dev.create") <name> [--desc "..."]` — 於 `module.source://<name>/` 建立標準 Core 2.0 模組骨架。
  - `@{task}("dev.check") [<module> | --all] [--strict] [--static-only]` — 驗證 Manifest v2、SDK 邊界、宿主隔離、Contributes Schema 與契約可編譯性。
- **建置、沙盒測試與熱部署**：
  - `@{task}("dev.build") <module> [--no-check] [--no-clean]` — 編譯三契約並產出確定性 `<ver>.build.zip`（搭配 `@{task}("core.install") <module>@build --force` 熱部署）。
  - `@{task}("dev.test") <module> [-k <pattern>] [--all-scopes] [--no-build] [--no-check]` — 於閉包隔離沙盒執行 `Logical` / `Contract` / `E2E` 測試（強制 `-W error::ResourceWarning`）。
- **變更集、Manifest 穿隧與發布**：
  - `@{task}("dev.change.add")` / `@{task}("dev.change.list")`、`@{task}("dev.manifest.show")` / `set` / `dep` / `pip`、`@{task}("dev.release_check")`（`[GATED]` 發布：`@{task}("dev.release")`、`@{task}("dev.index_patch")`）。
