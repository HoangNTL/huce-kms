from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import DocumentSourceType, DocumentStatus
from api.core.database import engine
from api.models.category import Category
from api.models.document import Document
from api.repositories.dashboard import DashboardRepository


async def test_dashboard_repository_excludes_soft_deleted_documents():
    """Verify soft-deleted documents are excluded from totals, status breakdown, storage, and categories."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            session = AsyncSession(bind=conn, expire_on_commit=False)
            repo = DashboardRepository(session)

            before_agg = await repo.get_document_aggregates()

            cat_name = f"SoftDeleteTestCat-{uuid4().hex[:8]}"
            category = Category(
                id=uuid4(),
                name=cat_name,
                slug=f"soft-delete-cat-{uuid4().hex[:8]}",
                description="Temporary test category",
            )
            session.add(category)
            await session.flush()

            active_doc = Document(
                id=uuid4(),
                title="Active Document",
                file_name="active.pdf",
                file_path="documents/active.pdf",
                file_size=4096,
                file_type="pdf",
                file_hash=uuid4().hex + uuid4().hex,
                source_type=DocumentSourceType.UPLOAD,
                status=DocumentStatus.INDEXED,
                category_id=category.id,
                deleted_at=None,
            )
            deleted_doc = Document(
                id=uuid4(),
                title="Soft Deleted Document",
                file_name="deleted.pdf",
                file_path="documents/deleted.pdf",
                file_size=999_999,
                file_type="pdf",
                file_hash=uuid4().hex + uuid4().hex,
                source_type=DocumentSourceType.UPLOAD,
                status=DocumentStatus.FAILED,
                category_id=category.id,
                deleted_at=datetime.now(UTC),
            )
            session.add_all([active_doc, deleted_doc])
            await session.flush()

            after_agg = await repo.get_document_aggregates()
            by_cat = await repo.get_documents_by_category()

            assert after_agg.total_documents == before_agg.total_documents + 1
            assert after_agg.indexed == before_agg.indexed + 1
            assert after_agg.failed == before_agg.failed
            assert after_agg.total_file_size_bytes == before_agg.total_file_size_bytes + 4096

            matching_cat = [row for row in by_cat if row[1] == cat_name]
            assert len(matching_cat) == 1
            assert matching_cat[0][2] == 1
        finally:
            await trans.rollback()
            await engine.dispose()
