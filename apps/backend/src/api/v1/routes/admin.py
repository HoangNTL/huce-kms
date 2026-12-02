"""Admin operational endpoints (audit logs inspection)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status
from sqlalchemy import desc, func, select

from api.core.dependencies import AdminUserDep, DatabaseDep, PaginationDep
from api.models.audit_log import AuditLog
from api.schemas.audit_log import AuditLogResponse
from api.schemas.common import BaseResponse, PaginatedData, PaginationMeta

router = APIRouter()


@router.get(
    "/audit-logs",
    response_model=BaseResponse[PaginatedData[AuditLogResponse]],
    status_code=status.HTTP_200_OK,
    summary="List audit logs with pagination and filters (Admin only)",
)
async def list_audit_logs(
    admin_user: AdminUserDep,
    db: DatabaseDep,
    pagination: PaginationDep,
    user_id: Annotated[UUID | None, Query(description="Filter by actor user_id")] = None,
    action: Annotated[str | None, Query(description="Filter by exact action name")] = None,
    from_date: Annotated[
        datetime | None,
        Query(description="Filter records created on or after this ISO-8601 timestamp"),
    ] = None,
    to_date: Annotated[
        datetime | None,
        Query(description="Filter records created on or before this ISO-8601 timestamp"),
    ] = None,
) -> BaseResponse[PaginatedData[AuditLogResponse]]:
    filters = []
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if action is not None and action.strip():
        filters.append(AuditLog.action == action.strip())
    if from_date is not None:
        filters.append(AuditLog.created_at >= from_date)
    if to_date is not None:
        filters.append(AuditLog.created_at <= to_date)

    count_stmt = select(func.count(AuditLog.id))
    data_stmt = (
        select(AuditLog)
        .order_by(desc(AuditLog.created_at))
        .offset(pagination.skip)
        .limit(pagination.limit)
    )
    for condition in filters:
        count_stmt = count_stmt.where(condition)
        data_stmt = data_stmt.where(condition)

    total = int((await db.execute(count_stmt)).scalar_one() or 0)
    rows = (await db.execute(data_stmt)).scalars().all()
    items = [AuditLogResponse.model_validate(row) for row in rows]

    return BaseResponse(
        message="Audit logs retrieved successfully.",
        data=PaginatedData(
            items=items,
            pagination=PaginationMeta.create(
                total=total,
                skip=pagination.skip,
                limit=pagination.limit,
            ),
        ),
    )
