"""Repository layer - the only module family that issues database queries."""

from app.repositories.analytics_repository import (
    ActivityRepository,
    AlertRepository,
    AnomalyRepository,
    AssessmentRepository,
    AuditRepository,
    DatasetRepository,
    ForecastRepository,
    ModelRunRepository,
    PlatformRepository,
    ReportRepository,
    ScenarioRepository,
    SeasonalFactorRepository,
    SystemEventRepository,
)
from app.repositories.base import BaseRepository
from app.repositories.identity_repository import (
    BusinessRepository,
    ReferenceRepository,
    RoleRepository,
    UserRepository,
)
from app.repositories.sales_repository import (
    ExpenseRepository,
    InventoryRepository,
    ProductCategoryRepository,
    SalesRepository,
)

__all__ = [
    "ActivityRepository",
    "AlertRepository",
    "AnomalyRepository",
    "AssessmentRepository",
    "AuditRepository",
    "BaseRepository",
    "BusinessRepository",
    "DatasetRepository",
    "ExpenseRepository",
    "ForecastRepository",
    "InventoryRepository",
    "ModelRunRepository",
    "PlatformRepository",
    "ProductCategoryRepository",
    "ReferenceRepository",
    "ReportRepository",
    "RoleRepository",
    "SalesRepository",
    "ScenarioRepository",
    "SeasonalFactorRepository",
    "SystemEventRepository",
    "UserRepository",
]
