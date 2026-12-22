import asyncio
import io
import logging
import re
import subprocess
from typing import Awaitable, Callable

from fastapi import UploadFile
from pypdf import PageObject, PdfReader
from pypdf.errors import DependencyError, PyPdfError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from backend.src.core import rate_limit
from backend.src.core.ai_api import PAGE_PROMPT, PICTURE_PROMPT, GlobalAPI
from backend.src.core.config import settings
from backend.src.exceptions.core import (
    ExceptionCustom,
    ExceptionRequest_400,
    ExceptionRequestValidation_400,
    ExceptionTooManyRequests_429,
)
from backend.src.models_schema.document.document import Document
from backend.src.models_schema.document.document_analysis import (
    DocumentAnalysis,
)
from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.miscellaneous.enums import DocumentType
from backend.src.models_schema.RAG.augmentation import DocumentAnalysisParams
from backend.src.models_schema.user.user import User
from backend.src.RAG.augmentation.core.specific_augmentations import (
    document_analysis_augmentation,
)
from backend.src.RAG.chunking import local_ocr
from backend.src.RAG.chunking.base import (
    DocumentExtractor,
    analysis_task_generator,
    check_document_length,
    gather_or_cancel,
    smart_splitter,
)
from backend.src.RAG.chunking.clean import clean_text, drop_repeated_lines

logger = logging.getLogger(__name__)


# Larger scans are shrunk: the text stays readable and the request stays small
MAX_SCAN_SIDE = 1600
# A smaller image is an icon or a logo
MIN_PICTURE_PIXELS = 40_000
# .VnTime (TCVN3) and VNI fonts store Vietnamese letters under the codes of other
# characters: "Tiếng Việt" is extracted as "TiÕng ViÖt"
LEGACY_FONT = re.compile(r"/(?:[A-Z]{6}\+)?(?:\.Vn|VNI-)")


def has_images(page: PageObject) -> bool:
    """Whether the page holds an image, without decoding any."""
    try:
        return len(page.images) > 0
    except Exception:  # broken resources: treated as a page without images
        return False


def largest_image_pixels(page: PageObject) -> int:
    """Width x height of the largest image drawn directly on the page, read from its
    dictionary so nothing is decoded."""
    try:
        xobjects = page["/Resources"].get_object().get("/XObject")
        if xobjects is None:
            return 0
        sizes = [
            int(xobject.get("/Width", 0)) * int(xobject.get("/Height", 0))
            for xobject in (ref.get_object() for ref in xobjects.get_object().values())
            if xobject.get("/Subtype") == "/Image"
        ]
    except Exception:
        return 0
    return max(sizes, default=0)


def has_legacy_font(page: PageObject) -> bool:
    """Whether the page uses a font from before Unicode."""
    try:
        fonts = page["/Resources"].get_object().get("/Font") or {}
        names = [
            str(font.get_object().get("/BaseFont", ""))
            for font in fonts.get_object().values()
        ]
    except Exception:  # no resources or broken ones
        return False
    return any(LEGACY_FONT.match(name) for name in names)


def page_image(page: PageObject) -> bytes | None:
    """The largest image of a page as a JPEG, or None when the page has none."""
    if largest_image_pixels(page) > settings.MAX_SCAN_PIXELS:
        raise ExceptionRequestValidation_400(
            "A page image of the PDF is too large. Please scan at a lower resolution."
        )
    try:
        images = [image.image for image in page.images if image.image is not None]
    except Exception:  # an image pypdf cannot decode: the page is skipped
        return None
    if not images:
        return None

    image = max(images, key=lambda picture: picture.width * picture.height)
    image = image.convert("RGB")
    image.thumbnail((MAX_SCAN_SIDE, MAX_SCAN_SIDE))
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=85)
    return output.getvalue()


async def ask_vision_model(image: bytes, prompt: str) -> str:
    upload = UploadFile(
        file=io.BytesIO(image),
        filename="page.jpg",
        headers=Headers({"content-type": "image/jpeg"}),
    )
    try:
        return await GlobalAPI.caption_image(upload, prompt)
    except ExceptionRequest_400:  # an answer without text: nothing on the page
        logger.warning("The vision model returned no text for a page")
        return ""


async def describe_pictures(image: bytes) -> str:
    """What the pictures of a page show. Empty on failure: the text is already known."""
    try:
        description = await ask_vision_model(image, PICTURE_PROMPT)
    except ExceptionCustom as error:
        logger.warning("Pictures of a page not read (%s)", type(error).__name__)
        return ""
    return "" if description.strip(" .\n").upper() == "NONE" else description


async def read_scanned_page(image: bytes) -> str:
    """
    Text of a scanned page. With OCR_ENGINE=TESSERACT the server reads it first, and
    the vision model is asked only when Tesseract is unsure or finds almost no text.
    """
    if settings.OCR_ENGINE == "TESSERACT" and local_ocr.available("tesseract"):
        try:
            text, confidence = await asyncio.to_thread(local_ocr.read_text, image)
        except (OSError, subprocess.SubprocessError) as error:
            logger.warning("Tesseract failed (%s), using the vision model", error)
        else:
            if (
                confidence >= settings.OCR_MIN_CONFIDENCE
                and len(text.strip()) >= settings.MIN_PAGE_TEXT_CHARS
            ):
                logger.info(
                    "Scanned page read by Tesseract (confidence %.0f)", confidence
                )
                return text
            logger.info(
                "Tesseract unsure (confidence %.0f), using the vision model", confidence
            )

    return await ask_vision_model(image, PAGE_PROMPT)


class PdfExtractor(DocumentExtractor):
    @classmethod
    def verify(cls, file: UploadFile) -> bool:
        # === Content type === #
        if file.content_type != "application/pdf":
            return False

        # === Header === #
        header = file.file.read(5)
        file.file.seek(0)

        if header != b"%PDF-":
            return False

        return True

    @classmethod
    async def extract(
        cls,
        user: User,
        session: AsyncSession,
        file: UploadFile,
        document: Document,
        subject_type_overwrite: bool,
    ) -> DocumentAnalysis | None:

        # Pages with text whose pictures are described too
        picture_pages: list[int] = []

        def read_pages() -> tuple[dict[int, str], dict[int, bytes]]:
            """
            The text of each page, and an image of each page the vision model must
            look at: a scan or a photo of a book page, a page in a font whose text
            cannot be used, and the first pages that have pictures next to their text.
            """
            reader = PdfReader(file.file)

            # Every page is embedded and analysed: a long book would spend the AI quota
            if len(reader.pages) > settings.MAX_PDF_PAGES:
                raise ExceptionRequestValidation_400(
                    f"The PDF has {len(reader.pages)} pages. The limit is "
                    f"{settings.MAX_PDF_PAGES}: please upload the lessons you need."
                )

            # PdfReader has moved the position: read the whole file from the start
            file.file.seek(0)
            pdf = file.file.read()
            file.file.seek(0)
            texts: dict[int, str] = {}
            scanned_pages = []
            for page_num, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                # Almost no text but an image: a scan, maybe with a watermark line
                if len(page_text.strip()) < settings.MIN_PAGE_TEXT_CHARS and has_images(
                    page
                ):
                    scanned_pages.append(page_num)
                elif page_text.strip():
                    texts[page_num] = page_text
                    if has_legacy_font(page):
                        scanned_pages.append(page_num)
                    elif (
                        len(picture_pages) < settings.MAX_PICTURE_PAGES
                        and MIN_PICTURE_PIXELS
                        <= largest_image_pixels(page)
                        <= settings.MAX_SCAN_PIXELS
                    ):
                        picture_pages.append(page_num)
            check_document_length("\n".join(texts.values()))

            # Counted before any image is decoded
            if len(scanned_pages) > settings.MAX_OCR_PAGES:
                raise ExceptionRequestValidation_400(
                    f"The PDF has {len(scanned_pages)} scanned pages (or pages in an old "
                    f"font). At most {settings.MAX_OCR_PAGES} can be read: please upload "
                    "fewer pages."
                )

            scans: dict[int, bytes] = {}
            seen_pages = scanned_pages + picture_pages
            if seen_pages and local_ocr.available("pdftoppm"):
                # The size check of page_image, before the whole page is drawn
                for page_num in scanned_pages:
                    if (
                        largest_image_pixels(reader.pages[page_num])
                        > settings.MAX_SCAN_PIXELS
                    ):
                        raise ExceptionRequestValidation_400(
                            "A page image of the PDF is too large. Please scan at a lower resolution."
                        )
                try:
                    return texts, local_ocr.render_pages(pdf, seen_pages, MAX_SCAN_SIDE)
                except (OSError, subprocess.SubprocessError) as error:
                    logger.warning("pdftoppm failed (%s), using the page images", error)
            for page_num in seen_pages:
                image = page_image(reader.pages[page_num])
                if image is not None:
                    scans[page_num] = image
            return texts, scans

        try:
            texts, images = await asyncio.to_thread(read_pages)
        except (PyPdfError, DependencyError) as error:
            logger.warning("Unreadable PDF (%s)", type(error).__name__)
            raise ExceptionRequestValidation_400(
                "The PDF is damaged or protected by a password. Please upload another copy."
            ) from error

        scans = {n: image for n, image in images.items() if n not in picture_pages}
        pictures = {n: image for n, image in images.items() if n in picture_pages}
        descriptions: dict[int, str] = {}

        # One vision request per page; the upload itself already counted one
        rate_limit.charge_ai_requests(str(user.id), len(scans) - 1)
        try:
            rate_limit.charge_ai_requests(str(user.id), len(pictures))
        except ExceptionTooManyRequests_429:
            pictures = {}  # the text can still be saved

        if scans or pictures:
            semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_LLM_CALLS)

            async def read_limited(
                read: Callable[[bytes], Awaitable[str]], image: bytes
            ) -> str:
                async with semaphore:
                    return await read(image)

            # A failed page fails the upload and stops the pages still waiting
            read_texts = await gather_or_cancel(
                *(read_limited(read_scanned_page, image) for image in scans.values()),
                *(
                    read_limited(describe_pictures, image)
                    for image in pictures.values()
                ),
            )
            texts.update(zip(scans, read_texts))
            descriptions.update(zip(pictures, read_texts[len(scans) :]))

        texts = drop_repeated_lines(
            {page_num: clean_text(page_text) for page_num, page_text in texts.items()}
        )
        # After the headers are gone: a footer must still be the last line of its page
        for page_num, description in descriptions.items():
            texts[page_num] = f"{texts[page_num]}\n\n{clean_text(description)}".strip()
        check_document_length("\n".join(texts.values()))

        if not any(page_text.strip() for page_text in texts.values()):
            raise ExceptionRequestValidation_400("No text could be read from this PDF.")

        def process():
            """
            Splits the pages into chunks, returning prepared chunks, chunks' metadata
            and raw text
            """
            prepared_chunks: list[str] = []
            chunk_metadata = []
            text_list = []
            chunk_index = 0

            for page_num in sorted(texts):
                page_text = texts[page_num]
                if not page_text.strip():
                    continue
                text_list.append(page_text)

                for chunk_text in smart_splitter.split_text(page_text):
                    # Adding metadata to chunk
                    embedding_content = (
                        f"Source: {DocumentType.PDF.value} file {document.name}, page {page_num + document.page_starts_at}:\n"
                        + chunk_text
                    )
                    prepared_chunks.append(embedding_content)
                    chunk_metadata.append(
                        {
                            "content": chunk_text,
                            "page": page_num,
                            "index": chunk_index,
                        }
                    )
                    chunk_index += 1

            return prepared_chunks, chunk_metadata, "\n".join(text_list)

        prepared_chunks, chunk_metadata, text = await asyncio.to_thread(process)

        # Updates text
        document.text = text

        # Runs tasks in parallel
        if prepared_chunks:
            # Defines tasks
            embed_task = GlobalAPI.mass_embed(prepared_chunks)

            params = DocumentAnalysisParams(
                prompt=text,
                name=document.name,
                subject_type=document.subject_type,
                document_type=document.type,
                personal_information=user.description,
            )
            final_prompt = document_analysis_augmentation(params)

            analysis_task = analysis_task_generator(
                session, final_prompt, document, subject_type_overwrite
            )

            # Calls LLM
            vectors, document_analysis = await gather_or_cancel(
                embed_task, analysis_task
            )

            # Saves the vectors
            embedded_chunks = [
                DocumentChunk(
                    content_original=metadata["content"],
                    content_embedded=vector,
                    document_page_num=metadata["page"],
                    document_chunk_index=metadata["index"],
                    document=document,
                )
                for metadata, vector in zip(chunk_metadata, vectors)
            ]

            session.add_all(embedded_chunks)

            # Saves the analysis
            document.document_analysis = document_analysis

            return document_analysis
