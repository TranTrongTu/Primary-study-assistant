import re
from typing import Sequence

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from backend.src.core.config import settings
from backend.src.models_schema.document.document import Document
from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.interaction.interaction import Interaction

PAGE_NUMBER = re.compile(r"\b(?:trang|page)\s+(\d{1,4})\b", re.IGNORECASE)


async def page_search(
    session: AsyncSession,
    interaction: Interaction,
    raw_prompt: str,
    embedded_prompt: list[float],
    document_id: int | None,
) -> Sequence[DocumentChunk]:
    """
    Chunks of the pages a question names ("bài 2 trang 15"), closest to it first. The
    other searches cannot do this: the page number is not part of a chunk's text.
    """
    pages = [int(number) for number in PAGE_NUMBER.findall(raw_prompt)]
    if not pages:
        return []

    query_page = (
        select(DocumentChunk)
        .join(Document)
        .where(
            Document.interaction_id == interaction.id,
            # Pages are stored from 0, the student sees them from page_starts_at
            (col(DocumentChunk.document_page_num) + Document.page_starts_at).in_(pages),
        )
        .order_by(DocumentChunk.content_embedded.cosine_distance(embedded_prompt))  # type: ignore
        .limit(settings.DEFAULT_N_CHUNKS_RETRIEVED)
    )

    if document_id:
        query_page = query_page.where(Document.id == document_id)

    return (await session.execute(query_page)).scalars().all()
