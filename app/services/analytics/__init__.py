"""Analytics subsystem: KPIs, comparisons, business intelligence and the
end-to-end analysis pipeline that runs after every data import."""

from app.services.analytics.comparative import ComparativeAnalytics
from app.services.analytics.kpi_service import KpiService
from app.services.analytics.pipeline import AnalyticsPipeline, run_analytics_for_all

__all__ = [
    "AnalyticsPipeline",
    "ComparativeAnalytics",
    "KpiService",
    "run_analytics_for_all",
]
