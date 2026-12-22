import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Coroutine
from types import CoroutineType
from typing import Any

from fastapi import UploadFile
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.src.core.ai_api import GlobalAPI
from backend.src.core.config import settings
from backend.src.exceptions.core import (
    ExceptionCustom,
    ExceptionLLMError_502,
    ExceptionRequestValidation_400,
)
from backend.src.models_schema.document.document import Document
from backend.src.models_schema.document.document_analysis import (
    DocumentAnalysis,
    DocumentAnalysisSchema,
    MaterialRecommendation,
    QuestionRecommendation,
)
from backend.src.models_schema.user.user import User

logger = logging.getLogger(__name__)

smart_splitter = RecursiveCharacterTextSplitter(
    chunk_size=settings.DEFAULT_CHUNK_SIZE,
    chunk_overlap=settings.DEFAULT_CHUNK_OVERLAP,
    # ". " and not ".": Vietnamese writes 12000 as 12.000
    separators=["\n\n", "\n", ". ", " ", ""],
)


class DocumentExtractor(ABC):
    @classmethod
    @abstractmethod
    def verify(cls, file: UploadFile) -> bool:
        """
        Verifies whether a file is of a certain format.
        """
        pass

    @classmethod
    @abstractmethod
    async def extract(
        cls,
        user: User,
        session: AsyncSession,
        file: UploadFile,
        document: Document,
        subject_type_overwrite: bool,
    ) -> DocumentAnalysis | None:
        """
        Extracts and saves chunks.
        """
        pass


async def gather_or_cancel(*coroutines: Coroutine[Any, Any, Any]) -> list[Any]:
    """
    Like asyncio.gather, but when one fails the others are cancelled instead of
    running on and spending AI quota for an upload that has already failed.
    """
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def check_document_length(text: str) -> None:
    """Every character is embedded and analysed: huge files would spend the AI quota."""
    if len(text) > settings.MAX_DOCUMENT_CHARS:
        raise ExceptionRequestValidation_400(
            "The file has too much text. Please upload only the lessons you need."
        )


def save_document_analysis(
    session: AsyncSession,
    analysis: str,
    document: Document,
    subject_type_overwrite: bool,
) -> DocumentAnalysis:
    """
    Validates and saves the document analysis.
    """
    validated_analysis = DocumentAnalysisSchema.model_validate_json(analysis)

    # Automatic subject type filling, validates based on 3 criteria: user's desire to overwrite, model's decision to overwrite, and whether the input type was null
    if (
        subject_type_overwrite
        and validated_analysis.subject_type_overwrite
        and document.subject_type is None
    ):
        document.subject_type = validated_analysis.subject_type

    material_recommendations = []
    for material_recommendation_schema in validated_analysis.material_recommendations:
        material_recommendation = MaterialRecommendation(
            **material_recommendation_schema.model_dump()
        )
        material_recommendations.append(material_recommendation)

    question_recommendations = []
    for question_recommendation_schema in validated_analysis.question_recommendations:
        question_recommendation = QuestionRecommendation(
            **question_recommendation_schema.model_dump()
        )
        question_recommendations.append(question_recommendation)

    document_analysis = DocumentAnalysis(
        summary=validated_analysis.summary,
        material_recommendations=material_recommendations,
        question_recommendations=question_recommendations,
    )

    session.add_all(material_recommendations)
    session.add_all(question_recommendations)
    session.add(document_analysis)

    return document_analysis


def analysis_task_generator(
    session: AsyncSession,
    final_prompt: str,
    document: Document,
    subject_type_overwrite: bool,
) -> CoroutineType[Any, Any, DocumentAnalysis | None]:
    """
    Generates an "analysis_task" (a Couroutine), ready to be awaited. It returns None
    when the analysis fails: the document can be searched without its summary, and
    reading it again would cost the AI quota twice.
    """

    async def perform_analysis() -> DocumentAnalysis:
        i_retry = 0
        while True:
            analysis = await GlobalAPI.generate_document_analysis(
                final_prompt, DocumentAnalysisSchema
            )

            try:
                document_analysis = save_document_analysis(
                    session, analysis, document, subject_type_overwrite
                )
                return document_analysis
            except ValidationError:
                i_retry += 1
                if i_retry >= settings.DEFAULT_N_GENERATION_RETRIES:
                    raise ExceptionLLMError_502(
                        "The AI service returned an answer in the wrong format. Please try again."
                    )

    async def analysis_or_none() -> DocumentAnalysis | None:
        try:
            return await perform_analysis()
        except ExceptionCustom as error:
            logger.warning("Document saved without analysis (%s)", type(error).__name__)
            return None

    analysis_task = analysis_or_none()

    return analysis_task
