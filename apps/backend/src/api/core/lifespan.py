import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.core.config import settings
from api.core.database import engine
from api.core.seeder import seed_initial_data

logger = logging.getLogger("huce_kms.lifespan")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage FastAPI application lifecycle (startup, schema verification, storage check, shutdown)."""
    # 1. Startup phase
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
            try:
                await conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_document_chunks_fts_simple "
                        "ON document_chunks USING GIN "
                        "(to_tsvector('simple', coalesce(context, '') || ' ' || content))"
                    )
                )
            except Exception as idx_err:
                logger.warning("[STARTUP] Could not ensure PostgreSQL FTS GIN index: %s", idx_err)
        logger.info("[STARTUP] Database connection verified.")
    except Exception as e:
        logger.error("[STARTUP] Database connection check failed: %s", e)
        raise

    if settings.AUTO_SEED:
        try:
            await seed_initial_data()
        except Exception as e:
            logger.error("[STARTUP] Initial data seeding error: %s", e)

    # Initialize Object Storage (MinIO bucket creation / local fallback check)
    try:
        from api.services.storage import get_storage_service
        await get_storage_service().ensure_bucket_exists()
        logger.info("[STARTUP] Object storage ready (backend=%s).", settings.STORAGE_BACKEND)
    except Exception as e:
        logger.warning("[STARTUP] Storage service initialization check: %s", e)

    # Recover any interrupted crawler sessions left over from previous process shutdown
    try:
        from api.repositories.crawl_session import CrawlSessionRepository
        recovered_count = await CrawlSessionRepository.recover_interrupted_sessions()
        if recovered_count > 0:
            logger.info("[STARTUP] Recovered %d interrupted crawl session(s).", recovered_count)
    except Exception as e:
        logger.warning("[STARTUP] Interrupted crawl sessions recovery: %s", e)

    try:
        from api.repositories.crawl_session import CrawlSessionRepository
        recovered_ingestions = await CrawlSessionRepository.recover_interrupted_ingestions()
        if recovered_ingestions > 0:
            logger.info("[STARTUP] Recovered %d interrupted crawler ingestion task(s).", recovered_ingestions)
    except SQLAlchemyError as e:
        logger.warning("[STARTUP] Interrupted crawler ingestion recovery: %s", e)

    # Recover any documents left in PROCESSING state past STUCK_MINUTES from previous process shutdown
    try:
        from api.repositories.document import DocumentRepository
        recovered_docs = await DocumentRepository.recover_interrupted_documents(
            stuck_minutes=settings.STUCK_MINUTES
        )
        if recovered_docs > 0:
            logger.info(
                "[STARTUP] Recovered %d stuck document(s) (threshold=%d min).",
                recovered_docs,
                settings.STUCK_MINUTES,
            )
    except Exception as e:
        logger.warning("[STARTUP] Interrupted documents recovery: %s", e)

    app.state.is_healthy = True
    logger.info("[STARTUP] %s ready (env=%s, debug=%s).", settings.PROJECT_NAME, settings.ENVIRONMENT, settings.DEBUG)

    scheduler_task: asyncio.Task[None] | None = None
    if settings.CRAWLER_SCHEDULER_ENABLED:
        from api.services.crawler.scheduler import CrawlScheduler

        scheduler_task = asyncio.create_task(CrawlScheduler().run(), name="crawler-scheduler")
        app.state.crawler_scheduler_task = scheduler_task

    # Yield control to FastAPI request handling
    yield

    # 2. Shutdown phase
    app.state.is_healthy = False
    if scheduler_task is not None:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("[SHUTDOWN] Crawler scheduler stopped with an error.")
    try:
        from api.core.providers import close_providers
        await close_providers()
    except Exception:
        pass
    await engine.dispose()
    logger.info("[SHUTDOWN] Database engine and Qdrant client disposed.")
