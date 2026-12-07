from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from api.constants.enums import DocumentSourceType, DocumentStatus
from api.schemas.category import CategoryResponse


class DocumentChunkResponse(BaseModel):
    id: UUID = Field(..., description="UUID point ID matching Qdrant Point ID")
    document_id: UUID
    chunk_index: int
    content: str
    context: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="chunk_metadata")
    page_number: int
    page_start: int = 1
    page_end: int = 1
    token_count: int
    content_hash: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class DocumentBase(BaseModel):
    title: str = Field(..., min_length=2, max_length=255, examples=["Academic Regulations 2026"])
    category_id: UUID | None = Field(default=None, description="Target category identifier")


class DocumentCreate(DocumentBase):
    pass


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    category_id: UUID | None = Field(default=None)
    is_deprecated: bool | None = Field(default=None, description="Mark document as superseded/deprecated")
    doc_number: str | None = Field(default=None, max_length=100, description="Official document number (e.g. 400/TB-ĐHXDHN)")
    issued_date: str | None = Field(default=None, max_length=32, description="Issued date (DD/MM/YYYY)")


class DocumentResponse(DocumentBase):
    id: UUID
    file_name: str
    file_path: str
    file_size: int
    file_type: str
    file_hash: str
    source_url: str | None = Field(default=None, description="Original web URL if ingested via crawler")
    source_type: DocumentSourceType = Field(default=DocumentSourceType.UPLOAD, description="Source: 1=upload, 2=crawler")
    status: DocumentStatus = Field(default=DocumentStatus.UPLOADED, description="Status: 0=uploaded, 1=pending, 2=processing, 3=indexed, 4=failed")
    is_deprecated: bool = Field(default=False, description="Whether this document is superseded/outdated")
    doc_number: str | None = Field(default=None, description="Official document number")
    issued_date: str | None = Field(default=None, description="Issued date (DD/MM/YYYY)")
    version: int = Field(default=1, description="Monotonic document version number")
    parent_document_id: UUID | None = Field(default=None, description="Previous version document ID if updated")
    created_by_id: UUID | None = Field(default=None, description="User who uploaded/created document")
    total_pages: int
    chunk_count: int
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = Field(default=None, description="Soft-delete timestamp if deleted")
    category: CategoryResponse | None = None
    download_url: str | None = Field(default=None, description="Presigned download or view URL for the original document")

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    @computed_field
    @property
    def status_name(self) -> str:
        return self.status.name_str if isinstance(self.status, DocumentStatus) else DocumentStatus(self.status).name_str

    @computed_field
    @property
    def status_label(self) -> str:
        return self.status.label if isinstance(self.status, DocumentStatus) else DocumentStatus(self.status).label

    @computed_field
    @property
    def source_type_name(self) -> str:
        return self.source_type.name_str if isinstance(self.source_type, DocumentSourceType) else DocumentSourceType(self.source_type).name_str

    @field_validator("status", mode="before")
    @classmethod
    def parse_status(cls, v: Any) -> DocumentStatus:
        if isinstance(v, DocumentStatus):
            return v
        if isinstance(v, int):
            return DocumentStatus(v)
        if isinstance(v, str):
            return DocumentStatus.from_str(v)
        return DocumentStatus.UPLOADED

    @field_validator("source_type", mode="before")
    @classmethod
    def parse_source_type(cls, v: Any) -> DocumentSourceType:
        if isinstance(v, DocumentSourceType):
            return v
        if isinstance(v, int):
            return DocumentSourceType(v)
        if isinstance(v, str):
            return DocumentSourceType.from_str(v)
        return DocumentSourceType.UPLOAD

    @computed_field
    @property
    def uploader_id(self) -> UUID | None:
        """Backward-compatibility accessor for uploader_id."""
        return self.created_by_id

    @field_validator("download_url", mode="before")
    @classmethod
    def filter_download_url(cls, v: Any) -> str | None:
        if isinstance(v, str):
            return v
        if v is None:
            return None
        # In unit tests with MagicMock models, attribute access produces a MagicMock
        if hasattr(v, "_mock_name") or type(v).__name__ in ("MagicMock", "AsyncMock"):
            return None
        return str(v)



class DocumentAssetResponse(BaseModel):
    file_name: str
    file_type: str
    download_url: str


class DocumentDetailResponse(DocumentResponse):
    chunks: list[DocumentChunkResponse] = Field(default_factory=list)
    related_documents: list[DocumentResponse] = Field(
        default_factory=list,
        description="Related documents sharing the same source URL (e.g. attached regulations/PDFs)",
    )
    assets: list[DocumentAssetResponse] = Field(
        default_factory=list,
        description="Attached image scans or illustrations stored on MinIO for this document",
    )


class DocumentDownloadUrlResponse(BaseModel):
    document_id: UUID
    file_name: str
    download_url: str
    expires_in_seconds: int = 3600


class DocumentPreviewPage(BaseModel):
    page_number: int
    text: str


class DocumentPreviewResponse(BaseModel):
    file_name: str
    file_size: int
    pages: list[DocumentPreviewPage]
    text: str


class DocumentUploadResponse(BaseModel):
    document: DocumentResponse
    message: str = Field(default="Document uploaded and queued for processing.")
