from typing import Annotated

from fastapi import APIRouter, Depends, status

from api.core.dependencies import AdminUserDep, DatabaseDep
from api.core.providers import get_vector_store
from api.repositories.dashboard import DashboardRepository
from api.schemas.common import BaseResponse
from api.schemas.dashboard import DashboardStatsResponse
from api.services.dashboard import DashboardService
from api.services.rag.vector_store import QdrantVectorStore
from api.services.storage import StorageService, get_storage_service

router = APIRouter()


def get_dashboard_service(
    db: DatabaseDep,
    qdrant_store: Annotated[QdrantVectorStore, Depends(get_vector_store)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
) -> DashboardService:
    return DashboardService(
        repo=DashboardRepository(db),
        vector_store=qdrant_store,
        storage_service=storage_service,
    )


DashboardServiceDep = Annotated[DashboardService, Depends(get_dashboard_service)]


@router.get(
    "/stats",
    response_model=BaseResponse[DashboardStatsResponse],
    status_code=status.HTTP_200_OK,
    summary="Get overall platform statistics and service health (Admin only)",
)
async def get_dashboard_stats(
    admin: AdminUserDep,
    service: DashboardServiceDep,
) -> BaseResponse[DashboardStatsResponse]:
    stats = await service.get_dashboard_stats()
    return BaseResponse(
        code="DASHBOARD_STATS_RETRIEVED",
        message="Platform dashboard statistics retrieved successfully.",
        data=stats,
    )
