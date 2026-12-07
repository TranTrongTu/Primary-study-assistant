from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.miscellaneous.enums import DocumentType
from backend.src.RAG.augmentation.formatters.chunks.base import (
    ContentFormatter,
)


class TextFormatter(ContentFormatter):
    @classmethod
    def format(
        cls, head_chunk: DocumentChunk, page_end: int, stitched_content: str
    ) -> str:
        return f"""[Excerpt]
Source:
- Type: {DocumentType.TEXT.value}
Contents:
{stitched_content}
"""
