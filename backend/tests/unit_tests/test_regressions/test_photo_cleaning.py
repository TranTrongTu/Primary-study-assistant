"""The text read from a photo is cleaned like the text of other documents."""

import io
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from PIL import Image
from sqlmodel import select

from backend.src.core.ai_api import GlobalAPI
from backend.src.models_schema.document.document_analysis import DocumentAnalysisSchema
from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.interaction.interaction import Interaction
from backend.src.models_schema.user.user import User
from backend.tests.utils.validators import validate_status_code

ANALYSIS = DocumentAnalysisSchema(
    summary="Bai doc.",
    subject_type="VIETNAMESE",
    subject_type_overwrite=False,
    material_recommendations=[],
    question_recommendations=[],
).model_dump_json()


@patch.object(GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS))
@patch.object(
    GlobalAPI, "caption_image", AsyncMock(return_value="Con   meo\u200b ngu.")
)
async def test_photo_text_is_cleaned(
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    image = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(image, format="PNG")

    response = await client.post(
        f"/api/document/{create_interaction_test.id}/upload",
        params={"subject_type": "VIETNAMESE", "subject_type_overwrite": "false"},
        files={"file": ("page.png", image.getvalue(), "image/png")},
    )

    validate_status_code(response, 200)
    chunk = (await session.execute(select(DocumentChunk))).scalar_one()
    assert chunk.content_original == "[IMAGE DESCRIPTION]: Con meo ngu."
