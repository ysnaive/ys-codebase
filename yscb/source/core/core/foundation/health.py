"""職責：統一下游健康檢查純值物件契約（HealthCheckItem / HealthCheckResult / HealthCheckInput）。
信任：欄位經純型別與嚴重度白名單校驗，跨模組零領域偏見傳遞。
不變量：全部凍結不可變且僅依賴 core.foundation.primitives。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Optional

from core.foundation.primitives import (
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
)

HEALTH_CHECK_SEVERITIES: Final[tuple[str, ...]] = ("ok", "warn", "action_required", "error")
_VALID_SEVERITY_SET: Final[frozenset[str]] = frozenset(HEALTH_CHECK_SEVERITIES)


@dataclass(frozen=True, slots=True)
class HealthCheckItem:
    """單一健康檢查細項（不可變值物件）。"""

    code: str
    severity: str
    message: str
    remediation_cmd: Optional[str] = None

    def __post_init__(self) -> None:
        """入欄位->驗非空字串與嚴重度白名單->凍結或拋ValueError"""
        require_pure_str(self.code, "HealthCheckItem.code", non_empty=True)
        require_pure_str(self.severity, "HealthCheckItem.severity", non_empty=True)
        if self.severity not in _VALID_SEVERITY_SET:
            raise ValueError(
                f"HealthCheckItem.severity must be one of {HEALTH_CHECK_SEVERITIES}, got {self.severity!r}"
            )
        require_pure_str(self.message, "HealthCheckItem.message", non_empty=True)
        if self.remediation_cmd is not None:
            require_pure_str(self.remediation_cmd, "HealthCheckItem.remediation_cmd", non_empty=True)


@dataclass(frozen=True, slots=True)
class HealthCheckResult:
    """單一模組健康探針聚合結果（不可變值物件）。"""

    status: str
    summary: str
    items: tuple[HealthCheckItem, ...] = ()

    def __post_init__(self) -> None:
        """入欄位->驗總狀態白名單、非空摘要與細項元組->凍結或拋ValueError"""
        require_pure_str(self.status, "HealthCheckResult.status", non_empty=True)
        if self.status not in _VALID_SEVERITY_SET:
            raise ValueError(
                f"HealthCheckResult.status must be one of {HEALTH_CHECK_SEVERITIES}, got {self.status!r}"
            )
        require_pure_str(self.summary, "HealthCheckResult.summary", non_empty=True)
        object.__setattr__(self, "items", require_typed_tuple(self.items, HealthCheckItem, "HealthCheckResult.items"))


@dataclass(frozen=True, slots=True)
class HealthCheckInput:
    """下游模組健康檢查探針標準輸入契約。"""

    remote: bool = False

    def __post_init__(self) -> None:
        """入欄位->驗remote為純bool->凍結或拋ValueError"""
        require_pure_bool(self.remote, "HealthCheckInput.remote")
