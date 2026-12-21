"""Dev 2.0 內部契約轉匯層與 Core 契約編譯內部 DTO。

職責邊界：統一自 `yscb.dev.sdk` 轉匯出所有公開 DTO、組態與 `TaskRef`（確保與下游共享
同一 `_yscb_v2_sdk_*` 類別身分，零雙載入分裂），並僅於此定義內部 `core.compile_contracts` DTO。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Mapping, Optional

from core.surface.sdk import TaskRef
from core.surface.sdk.advanced import JsonValue
from yscb.dev.sdk import (
    DEV_BUILD_REF,
    DEV_CHANGE_ADD_REF,
    DEV_CHANGE_CLEAR_REF,
    DEV_CHANGE_LIST_REF,
    DEV_CHECK_REF,
    DEV_CREATE_REF,
    DEV_EXTENSION_POINTS,
    DEV_INDEX_PATCH_REF,
    DEV_MANIFEST_DEP_REF,
    DEV_MANIFEST_PIP_REF,
    DEV_MANIFEST_SET_REF,
    DEV_MANIFEST_SHOW_REF,
    DEV_MODULE_RELEASED_EVENT,
    DEV_RELEASE_CHECK_REF,
    DEV_RELEASE_REF,
    DEV_TEST_REF,
    BuildModuleInput,
    BuildModuleOutput,
    BuiltModuleRecord,
    ChangeAddInput,
    ChangeAddOutput,
    ChangeClearInput,
    ChangeClearOutput,
    ChangeListInput,
    ChangeListOutput,
    ChangeRecord,
    CheckConfig,
    CheckFinding,
    CheckIssue,
    CheckModuleInput,
    CheckModuleOutput,
    CheckSeverity,
    CheckValidatorContribution,
    CheckValidatorInput,
    CheckValidatorOutput,
    CreateModuleInput,
    CreateModuleOutput,
    DevConfig,
    IndexPatchInput,
    IndexPatchOutput,
    ManifestDepInput,
    ManifestPipInput,
    ManifestSetInput,
    ManifestShowInput,
    ManifestShowOutput,
    ManifestUpdateOutput,
    ModuleChangesSummary,
    ModuleCheckReport,
    ModuleReleaseCheckReport,
    ModuleReleasedEventPayload,
    ModuleTestReport,
    ReleaseCheckInput,
    ReleaseCheckOutput,
    ReleaseConfig,
    ReleaseModuleInput,
    ReleaseModuleOutput,
    ReleaseRetentionConfig,
    ReleasedModuleRecord,
    TestCaseRecord,
    TestConfig,
    TestModuleInput,
    TestModuleOutput,
)


@dataclass(frozen=True, slots=True)
class CompileContractsRequest:
    """呼叫 core.compile_contracts 系統任務之強型別請求 DTO。"""

    module_id: str
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class CompileContractsReply:
    """接收 core.compile_contracts 系統任務之強型別回應 DTO。"""

    module_id: str
    version: str
    tier: int
    tasks_index: Mapping[str, JsonValue]
    config_schema: Optional[Mapping[str, JsonValue]] = None
    contributes_schema: Optional[Mapping[str, JsonValue]] = None
    compiled_with: str = "core_subprocess"


CORE_COMPILE_CONTRACTS_REF: Final[TaskRef[CompileContractsRequest, CompileContractsReply]] = TaskRef(
    task_id="core.compile_contracts",
    input_type=CompileContractsRequest,
    output_type=CompileContractsReply,
)

__all__: tuple[str, ...] = (
    "CORE_COMPILE_CONTRACTS_REF",
    "CompileContractsReply",
    "CompileContractsRequest",
    "BuildModuleInput",
    "BuildModuleOutput",
    "BuiltModuleRecord",
    "ChangeAddInput",
    "ChangeAddOutput",
    "ChangeClearInput",
    "ChangeClearOutput",
    "ChangeListInput",
    "ChangeListOutput",
    "ChangeRecord",
    "CheckConfig",
    "CheckFinding",
    "CheckIssue",
    "CheckModuleInput",
    "CheckModuleOutput",
    "CheckSeverity",
    "CheckValidatorContribution",
    "CheckValidatorInput",
    "CheckValidatorOutput",
    "CreateModuleInput",
    "CreateModuleOutput",
    "DEV_BUILD_REF",
    "DEV_CHANGE_ADD_REF",
    "DEV_CHANGE_CLEAR_REF",
    "DEV_CHANGE_LIST_REF",
    "DEV_CHECK_REF",
    "DEV_CREATE_REF",
    "DEV_EXTENSION_POINTS",
    "DEV_INDEX_PATCH_REF",
    "DEV_MANIFEST_DEP_REF",
    "DEV_MANIFEST_PIP_REF",
    "DEV_MANIFEST_SET_REF",
    "DEV_MANIFEST_SHOW_REF",
    "DEV_MODULE_RELEASED_EVENT",
    "DEV_RELEASE_CHECK_REF",
    "DEV_RELEASE_REF",
    "DEV_TEST_REF",
    "DevConfig",
    "IndexPatchInput",
    "IndexPatchOutput",
    "ManifestDepInput",
    "ManifestPipInput",
    "ManifestSetInput",
    "ManifestShowInput",
    "ManifestShowOutput",
    "ManifestUpdateOutput",
    "ModuleChangesSummary",
    "ModuleCheckReport",
    "ModuleReleaseCheckReport",
    "ModuleReleasedEventPayload",
    "ModuleTestReport",
    "ReleaseCheckInput",
    "ReleaseCheckOutput",
    "ReleaseConfig",
    "ReleaseModuleInput",
    "ReleaseModuleOutput",
    "ReleaseRetentionConfig",
    "ReleasedModuleRecord",
    "TestCaseRecord",
    "TestConfig",
    "TestModuleInput",
    "TestModuleOutput",
)
