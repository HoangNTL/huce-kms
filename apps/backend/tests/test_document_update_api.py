import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

from api.core.exceptions import BadRequestException, ConflictException, EntityNotFoundException
from api.schemas.document import DocumentUpdate
from api.services.document import DocumentService


class TestDocumentUpdateService(unittest.TestCase):
    def test_delete_document_asset_is_scoped_to_its_asset_directory(self):
        async def _test():
            from types import SimpleNamespace

            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            doc_repo = AsyncMock()
            doc_repo.get_by_id.return_value = SimpleNamespace(
                id=doc_id,
                file_path="documents/crawler/2026/12/article/content.md",
            )
            storage_service = AsyncMock()
            service = DocumentService(
                doc_repo,
                AsyncMock(),
                AsyncMock(),
                AsyncMock(),
                AsyncMock(),
                storage_service=storage_service,
            )

            await service.delete_document_asset(doc_id, "notice.jpg")

            storage_service.delete_file_strict.assert_awaited_once_with(
                "documents/crawler/2026/12/article/assets/notice.jpg"
            )

            with self.assertRaises(BadRequestException):
                await service.delete_document_asset(doc_id, "../other.jpg")
            storage_service.delete_file_strict.assert_awaited_once()

        asyncio.run(_test())

    def test_image_upload_does_not_create_document_when_ocr_fails(self):
        async def _test():
            from unittest.mock import patch

            doc_repo = AsyncMock()
            doc_repo.get_by_file_hash.return_value = None
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()
            storage_service = AsyncMock()
            service = DocumentService(
                doc_repo,
                chunk_repo,
                category_repo,
                embedder,
                vector_store,
                storage_service=storage_service,
            )

            with (
                patch.object(
                    service.parser,
                    "parse_async",
                    side_effect=BadRequestException(message="Không tìm thấy văn bản trong ảnh."),
                ) as parse_mock,
                self.assertRaises(BadRequestException),
            ):
                await service.upload_and_process_document(
                    file_bytes=b"image-bytes",
                    file_name="notice.png",
                    title="Thông báo",
                    run_in_background=True,
                )

            parse_mock.assert_awaited_once()
            storage_service.upload_file.assert_not_awaited()
            doc_repo.create.assert_not_awaited()

        asyncio.run(_test())

    def test_update_document_title_and_category(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            now = datetime.now(timezone.utc)
            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            cat_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef2")
            user_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef1")

            mock_category = MagicMock()
            mock_category.id = cat_id
            mock_category.name = "New Category"
            mock_category.slug = "new-cat"
            mock_category.description = "Desc"
            mock_category.created_at = now
            mock_category.updated_at = now
            mock_doc = MagicMock(
                id=doc_id,
                title="Old Title",
                category_id=None,
                file_name="test.pdf",
                file_path="uploads/test.pdf",
                file_size=1024,
                file_type="pdf",
                file_hash="hash123",
                source_url=None,
                source_type=1,
                status="indexed",
                is_deprecated=False,
                parent_document_id=None,
                version=1,
                doc_number=None,
                issued_date=None,
                deleted_at=None,
                created_by_id=user_id,
                total_pages=1,
                chunk_count=2,
                error_message=None,
                created_at=now,
                updated_at=now,
                category=mock_category,
            )
            doc_repo.get_by_id.return_value = mock_doc
            category_repo.get_by_id.return_value = mock_category
            doc_repo.update.return_value = mock_doc
            doc_repo.get_with_category.return_value = mock_doc

            service = DocumentService(doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock())
            res = await service.update_document(doc_id, DocumentUpdate(title="New Title", category_id=cat_id))

            self.assertEqual(mock_doc.title, "New Title")
            self.assertEqual(mock_doc.category_id, cat_id)
            self.assertEqual(res.title, "New Title")
            vector_store.update_payload_by_document_id.assert_awaited_once_with(
                document_id=doc_id,
                payload={"category_id": cat_id, "title": "New Title"},
            )
        asyncio.run(_test())

    def test_update_document_unassign_category(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            now = datetime.now(timezone.utc)
            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            cat_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef2")
            user_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef1")

            mock_doc = MagicMock(
                id=doc_id,
                title="Current Title",
                category_id=cat_id,
                file_name="test.pdf",
                file_path="uploads/test.pdf",
                file_size=1024,
                file_type="pdf",
                file_hash="hash123",
                source_url=None,
                source_type=1,
                status="indexed",
                is_deprecated=False,
                parent_document_id=None,
                version=1,
                doc_number=None,
                issued_date=None,
                deleted_at=None,
                created_by_id=user_id,
                total_pages=1,
                chunk_count=2,
                error_message=None,
                created_at=now,
                updated_at=now,
                category=None,
            )
            doc_repo.get_by_id.return_value = mock_doc
            doc_repo.update.return_value = mock_doc
            doc_repo.get_with_category.return_value = mock_doc

            service = DocumentService(doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock())
            res = await service.update_document(doc_id, DocumentUpdate(category_id=None))

            self.assertIsNone(mock_doc.category_id)
            category_repo.get_by_id.assert_not_called()
            vector_store.update_payload_by_document_id.assert_awaited_once_with(
                document_id=doc_id,
                payload={"category_id": None},
            )
        asyncio.run(_test())

    def test_update_document_not_found_raises(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            random_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef9")
            doc_repo.get_by_id.return_value = None
            service = DocumentService(doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock())

            with self.assertRaises(EntityNotFoundException):
                await service.update_document(random_id, DocumentUpdate(title="Non-existent"))
        asyncio.run(_test())

    def test_update_invalid_category_raises(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            invalid_cat_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef9")
            mock_doc = MagicMock(id=doc_id, title="Valid Doc", category_id=None)
            doc_repo.get_by_id.return_value = mock_doc
            category_repo.get_by_id.return_value = None  # Category not found!

            service = DocumentService(doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock())
            with self.assertRaises(EntityNotFoundException):
                await service.update_document(doc_id, DocumentUpdate(category_id=invalid_cat_id))
        asyncio.run(_test())

    def test_soft_delete_document(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            mock_doc = MagicMock(id=doc_id, title="Doc to Soft Delete", deleted_at=None)
            doc_repo.get_by_id.return_value = mock_doc

            service = DocumentService(doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock())
            await service.delete_document(doc_id)

            # Assert Qdrant vector deletion called (Hard delete vectors)
            vector_store.delete_by_document_id.assert_awaited_once_with(doc_id)
            # Assert soft_delete was called on repository (NOT hard delete)
            doc_repo.soft_delete.assert_awaited_once_with(mock_doc)
            doc_repo.delete.assert_not_called()
        asyncio.run(_test())

    def test_restore_document(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            now = datetime.now(timezone.utc)
            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            chunk_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef3")
            mock_chunk = MagicMock(
                id=chunk_id,
                chunk_index=0,
                content="Nội dung điều 1 về đào tạo.",
                context="Chương I > Điều 1",
                chunk_metadata={"article": "Điều 1"},
                token_count=10,
                page_number=1,
                page_start=1,
                page_end=1,
                content_hash="chunkhash1",
            )
            mock_doc = MagicMock(
                id=doc_id,
                title="Doc to Restore",
                deleted_at=now,
                category_id=None,
                file_name="test.pdf",
                file_path="uploads/test.pdf",
                file_size=1024,
                file_type="pdf",
                file_hash="hash123",
                source_url=None,
                source_type=1,
                status="indexed",
                is_deprecated=False,
                parent_document_id=None,
                version=1,
                doc_number=None,
                issued_date=None,
                created_by_id=None,
                total_pages=1,
                chunk_count=1,
                error_message=None,
                created_at=now,
                updated_at=now,
                category=None,
            )
            doc_repo.get_by_id.return_value = mock_doc
            doc_repo.get_by_file_hash.return_value = None
            doc_repo.get_with_chunks.return_value = MagicMock(chunks=[mock_chunk])
            doc_repo.get_with_category.return_value = mock_doc
            embedder.embed_texts.return_value = MagicMock(embeddings=[[0.05] * 768])

            service = DocumentService(doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock())
            restored = await service.restore_document(doc_id)

            doc_repo.restore.assert_awaited_once_with(mock_doc)
            embedder.embed_texts.assert_awaited_once_with(["Chương I > Điều 1\nNội dung điều 1 về đào tạo."])
            vector_store.upsert_chunks.assert_awaited_once()
            upsert_args = vector_store.upsert_chunks.call_args.args
            self.assertEqual(len(upsert_args), 2)
            self.assertEqual(upsert_args[0][0]["context"], "Chương I > Điều 1")
            self.assertEqual(upsert_args[0][0]["metadata"], {"article": "Điều 1"})
            self.assertEqual(upsert_args[0][0]["content_hash"], "chunkhash1")
            self.assertEqual(upsert_args[1], [[0.05] * 768])
            self.assertEqual(restored.id, doc_id)
        asyncio.run(_test())

    def test_restore_document_raises_conflict_when_active_duplicate_exists(self):
        async def _test():
            doc_repo = AsyncMock()
            now = datetime.now(timezone.utc)
            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            deleted_doc = MagicMock(
                id=doc_id,
                title="Deleted Duplicate",
                deleted_at=now,
                file_hash="dup_hash_123",
            )
            active_doc = MagicMock(id=UUID("018e3a2b-7c10-7b56-8a5e-851944621ef9"))
            doc_repo.get_by_id.return_value = deleted_doc
            doc_repo.get_by_file_hash.return_value = active_doc

            service = DocumentService(
                doc_repo, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(), storage_service=AsyncMock()
            )
            with self.assertRaises(ConflictException):
                await service.restore_document(doc_id)

            doc_repo.restore.assert_not_awaited()
        asyncio.run(_test())

    def test_process_document_parent_deprecation_uses_savepoint_and_survives_db_error(self):
        async def _test():
            from api.constants.enums import DocumentSourceType, DocumentStatus

            now = datetime.now(timezone.utc)
            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            parent_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef8")

            events: list[str] = []

            class _FakeSavepoint:
                async def __aenter__(self):
                    events.append("enter_savepoint")
                    return self

                async def __aexit__(self, exc_type, exc, tb):
                    events.append("rollback_savepoint" if exc_type else "release_savepoint")
                    return False

            doc_repo = AsyncMock()
            doc_repo.session = MagicMock()
            doc_repo.session.begin_nested.side_effect = lambda: _FakeSavepoint()

            indexed_doc = MagicMock(
                id=doc_id,
                title="New Version",
                category_id=None,
                file_name="new.pdf",
                file_path="documents/upload/2026/12/doc/new.pdf",
                file_size=1024,
                file_type="pdf",
                file_hash="hash_new",
                source_url=None,
                source_type=DocumentSourceType.UPLOAD,
                status=DocumentStatus.INDEXED,
                is_deprecated=False,
                doc_number=None,
                issued_date=None,
                deleted_at=None,
                created_by_id=None,
                total_pages=1,
                chunk_count=1,
                error_message=None,
                created_at=now,
                updated_at=now,
                category=None,
                parent_document_id=parent_id,
                version=2,
            )
            parent_doc = MagicMock(id=parent_id, is_deprecated=False)

            doc_repo.get_by_id.return_value = parent_doc
            doc_repo.get_with_category.return_value = indexed_doc

            storage_service = AsyncMock()
            storage_service.get_presigned_download_url.return_value = "https://example.com/new.pdf"

            service = DocumentService(
                doc_repo, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(), storage_service=storage_service
            )
            service.ingestion = AsyncMock()
            service.ingestion.process_document.return_value = indexed_doc
            service.update_document = AsyncMock(side_effect=RuntimeError("DB write failed"))

            res = await service.process_document(doc_id, run_in_background=False)

            self.assertEqual(res.id, doc_id)
            self.assertEqual(events, ["enter_savepoint", "rollback_savepoint"])
            doc_repo.session.begin_nested.assert_called_once()
        asyncio.run(_test())

    def test_upload_and_process_document_background(self):
        async def _test():
            from api.constants.enums import DocumentStatus

            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()
            storage_service = AsyncMock()

            now = datetime.now(timezone.utc)
            doc_repo.get_by_file_hash.return_value = None
            doc_repo.get_with_category.return_value = None
            storage_service.upload_file.return_value = "documents/upload/2026/11/doc/sample.pdf"
            storage_service.get_presigned_download_url.return_value = "https://example.com/sample.pdf"

            def _create_doc(doc):
                doc.created_at = now
                doc.updated_at = now
                return doc

            doc_repo.create.side_effect = _create_doc

            service = DocumentService(
                doc_repo,
                chunk_repo,
                category_repo,
                embedder,
                vector_store,
                storage_service=storage_service,
            )
            resp = await service.upload_and_process_document(
                file_bytes=b"%PDF-1.4 test content",
                file_name="sample.pdf",
                title="Quy chế đào tạo",
                run_in_background=True,
            )

            self.assertEqual(resp.status, DocumentStatus.PROCESSING.value)
            doc_repo.create.assert_awaited_once()
            embedder.generate_embeddings_batch.assert_not_awaited()
            vector_store.upsert_chunks.assert_not_awaited()
        asyncio.run(_test())

    def test_update_document_governance_metadata_syncs_pg_and_qdrant_and_deletes_cleared_keys(self):
        async def _test():
            doc_repo = AsyncMock()
            chunk_repo = AsyncMock()
            chunk_repo.session = AsyncMock()
            category_repo = AsyncMock()
            embedder = AsyncMock()
            vector_store = AsyncMock()

            now = datetime.now(timezone.utc)
            doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            mock_chunk = MagicMock(
                chunk_metadata={"chunk_type": "body", "doc_number": "400/TB-ĐHXDHN", "years": ["2026"]}
            )
            chunk_repo.get_by_document_id.return_value = [mock_chunk]

            mock_doc = MagicMock(
                id=doc_id,
                title="TB 400",
                category_id=None,
                file_name="tb400.pdf",
                file_path="documents/upload/tb400.pdf",
                file_size=1024,
                file_type="pdf",
                file_hash="hash400",
                source_url=None,
                source_type=1,
                status="indexed",
                is_deprecated=False,
                parent_document_id=None,
                version=1,
                doc_number="400/TB-ĐHXDHN",
                issued_date=None,
                deleted_at=None,
                created_by_id=None,
                total_pages=2,
                chunk_count=1,
                error_message=None,
                created_at=now,
                updated_at=now,
                category=None,
            )
            doc_repo.get_by_id.return_value = mock_doc
            doc_repo.update.return_value = mock_doc
            doc_repo.get_with_category.return_value = mock_doc

            service = DocumentService(
                doc_repo, chunk_repo, category_repo, embedder, vector_store, storage_service=AsyncMock()
            )

            # 1. Set is_deprecated=True and issued_date="10/11/2026"
            res = await service.update_document(
                doc_id, DocumentUpdate(is_deprecated=True, issued_date="10/11/2026")
            )
            self.assertTrue(res.is_deprecated)
            self.assertEqual(res.issued_date, "10/11/2026")
            self.assertTrue(mock_chunk.chunk_metadata["is_deprecated"])
            self.assertEqual(mock_chunk.chunk_metadata["issued_date"], "10/11/2026")
            vector_store.update_payload_by_document_id.assert_awaited_once_with(
                document_id=doc_id,
                payload={"is_deprecated": True},
            )
            vector_store.update_metadata_by_document_id.assert_awaited_once_with(
                document_id=doc_id,
                metadata_updates={"is_deprecated": True, "issued_date": "10/11/2026"},
                delete_keys=None,
            )

            # 2. Clear doc_number=None -> popped from PG chunk metadata and deleted in Qdrant
            vector_store.update_metadata_by_document_id.reset_mock()
            await service.update_document(doc_id, DocumentUpdate(doc_number=None))
            self.assertNotIn("doc_number", mock_chunk.chunk_metadata)
            vector_store.update_metadata_by_document_id.assert_awaited_once_with(
                document_id=doc_id,
                metadata_updates=None,
                delete_keys=["doc_number"],
            )
        asyncio.run(_test())


if __name__ == "__main__":
    unittest.main()
