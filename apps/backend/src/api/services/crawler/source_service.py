from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from api.core.exceptions import (
    BadRequestException,
    ConflictException,
    EntityNotFoundException,
)
from api.models.crawl_source import CrawlSource
from api.repositories.crawl_source import CrawlSourceRepository
from api.schemas.crawl_source import CrawlSourceCreate, CrawlSourceUpdate
from api.services.crawler.cron import next_cron_run, validate_cron_expression
from api.services.crawler.discovery.url_normalizer import UrlNormalizer


class CrawlSourceService:
    """Validate and manage crawler source configuration."""

    def __init__(
        self,
        repository: CrawlSourceRepository,
        normalizer: UrlNormalizer | None = None,
    ) -> None:
        self.repository = repository
        self.normalizer = normalizer or UrlNormalizer()

    def _normalize_url(self, url: str) -> str:
        normalized = self.normalizer.normalize(url)
        if normalized is None:
            raise BadRequestException(
                message=(
                    "Source URL must be an HTTP(S) URL on an allowed crawler domain."
                )
            )
        return normalized

    @staticmethod
    def _validate_cron(expression: str | None) -> str | None:
        if expression is None:
            return None
        try:
            return validate_cron_expression(expression)
        except ValueError as exc:
            raise BadRequestException(message=str(exc)) from exc

    @classmethod
    def _next_run_at(cls, expression: str | None, now: datetime) -> datetime | None:
        normalized = cls._validate_cron(expression)
        if normalized is None:
            return None
        try:
            return next_cron_run(normalized, now)
        except ValueError as exc:
            raise BadRequestException(message=str(exc)) from exc

    async def list_sources(self, *, skip: int = 0, limit: int = 100) -> list[CrawlSource]:
        return await self.repository.list_sources(skip=skip, limit=limit)

    async def create_source(self, payload: CrawlSourceCreate) -> CrawlSource:
        normalized_url = self._normalize_url(payload.url)
        schedule_cron = self._validate_cron(payload.schedule_cron)
        if await self.repository.get_by_normalized_url(normalized_url):
            raise ConflictException(message="A crawl source already exists for this URL.")

        now = datetime.now(UTC)
        source = CrawlSource(
            name=payload.name,
            url=payload.url,
            normalized_url=normalized_url,
            crawl_depth=payload.crawl_depth,
            schedule_cron=schedule_cron,
            is_active=payload.is_active,
            next_run_at=self._next_run_at(schedule_cron, now),
        )
        try:
            return await self.repository.create(source)
        except IntegrityError as exc:
            raise ConflictException(message="A crawl source already exists for this URL.") from exc

    async def update_source(
        self,
        source_id: UUID,
        payload: CrawlSourceUpdate,
    ) -> CrawlSource:
        source = await self.repository.get_by_id(source_id)
        if source is None:
            raise EntityNotFoundException(entity_name="Crawl source", entity_id=source_id)

        changes = payload.model_dump(exclude_unset=True)
        if "name" in changes and changes["name"] is None:
            raise BadRequestException(message="Source name cannot be null.")
        if "crawl_depth" in changes and changes["crawl_depth"] is None:
            raise BadRequestException(message="Crawl depth cannot be null.")
        if "is_active" in changes and changes["is_active"] is None:
            raise BadRequestException(message="Source active status cannot be null.")

        if "url" in changes:
            if changes["url"] is None:
                raise BadRequestException(message="Source URL cannot be null.")
            normalized_url = self._normalize_url(changes["url"])
            existing = await self.repository.get_by_normalized_url(normalized_url)
            if existing is not None and existing.id != source.id:
                raise ConflictException(message="A crawl source already exists for this URL.")
            source.url = changes["url"]
            source.normalized_url = normalized_url

        schedule_changed = "schedule_cron" in changes
        if schedule_changed:
            schedule_cron = self._validate_cron(changes["schedule_cron"])
            source.schedule_cron = schedule_cron
            source.next_run_at = self._next_run_at(schedule_cron, datetime.now(UTC))
            source.claimed_until = None
            source.claim_token = None

        for field in ("name", "crawl_depth", "is_active"):
            if field in changes:
                setattr(source, field, changes[field])

        if "url" in changes or "crawl_depth" in changes:
            source.claimed_until = None
            source.claim_token = None
            if source.schedule_cron and not schedule_changed:
                source.next_run_at = self._next_run_at(
                    source.schedule_cron,
                    datetime.now(UTC),
                )

        if changes.get("is_active") is False:
            source.claimed_until = None
            source.claim_token = None
        elif (
            changes.get("is_active") is True
            and source.schedule_cron
            and not schedule_changed
        ):
            now = datetime.now(UTC)
            if source.next_run_at is None or source.next_run_at <= now:
                source.next_run_at = self._next_run_at(source.schedule_cron, now)

        try:
            return await self.repository.update(source)
        except IntegrityError as exc:
            raise ConflictException(message="A crawl source already exists for this URL.") from exc

    async def delete_source(self, source_id: UUID) -> None:
        source = await self.repository.get_by_id(source_id)
        if source is None:
            raise EntityNotFoundException(entity_name="Crawl source", entity_id=source_id)
        await self.repository.delete(source)
