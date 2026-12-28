# Test Plan & Verification Report

> **Date**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

---

@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)## 1. Automated Test Cases & Traceability Matrix

> **Rule**: `FT/ET` MUST cite actual new/updated test files & methods (`FR/EC/NFR` for `code.full`; `REV-XX` for `code.iterate`); `RT` cites full affected subsystem regressions.

| Test ID | Test Type | Verification Target & Assertions | Mapped Req | Test File / Method or Command |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | Unit Test (New / Updated) | [TBD: core positive behavior & assertions] | FR-01 / REV-01 | [TBD: exact test file & method] |
| **ET-01** | Edge / Failure (New / Updated) | [TBD: invalid input, error code & recovery] | EC-01 / REV-01 | [TBD: exact test file & method] |
| **RT-01** | Subsystem Regression | [TBD: full affected subsystem regression] | NFR-01 / REV-01 | [TBD: exact regression command] |
@{if.else}()## 1. Build & Manual Verification Items

> **Mode (`testing: off`)**: List build/static checks and manual verification steps.

| Check ID | Check Type | Verification Target & Expected Result | Mapped Req | Method / Command |
| :--- | :--- | :--- | :--- | :--- |
| **VR-01** | Build / Manual | [TBD: zero-error build or manual check] | FR-01 | [TBD: command or manual steps] |
@{if.end}()
---

@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)## 2. Automated Test Execution Log

> **Real-Execution Rule**: Quote verbatim outputs only; fix root causes on failure — NEVER relax assertions.

| Test ID | Execution Status | Real Execution Log Summary / Root Cause | Verified At |
| :--- | :---: | :--- | :---: |
| **FT-01** | [Pending] | [TBD: verbatim summary & pass count] | [YYYY-MM-DD HH:MM] |
@{if.else}()## 2. Build & Manual Verification Evidence Log

| Check ID | Execution Status | Evidence Summary / Notes | Verified At |
| :--- | :---: | :--- | :---: |
| **VR-01** | [Pending] | [TBD: build/static or manual results] | [YYYY-MM-DD HH:MM] |
@{if.end}()
---

## 3. Manual / UX Verification & Developer Acceptance Sign-Off

> **Binary Sign-Off**: NEVER check without developer confirmation. Once approved, check `- [x]` with `[PASSED]` or `[SKIPPED/WAIVED]` on the same line.

- [ ] **UX-01**: [TBD: manual/UX steps & expected outcome] (Awaiting developer sign-off)
