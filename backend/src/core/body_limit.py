"""
Refuses request bodies that are too large while they arrive. The check on an uploaded
file only runs after the whole body has been received and written to disk.
"""

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.src.core.config import settings

# Room for the multipart wrapping around the largest allowed file
_OVERHEAD_BYTES = 1024 * 1024
_MESSAGE = "The request is too large."


class BodySizeLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        limit = settings.MAX_UPLOAD_BYTES + _OVERHEAD_BYTES
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            response = JSONResponse(status_code=413, content={"message": _MESSAGE})
            return await response(scope, receive, send)

        # A chunked request declares no length: count what actually arrives
        received = 0

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(status_code=413, detail=_MESSAGE)
            return message

        await self.app(scope, counting_receive, send)
