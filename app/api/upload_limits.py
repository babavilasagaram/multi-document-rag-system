"""Bound uploads before FastAPI parses multipart files, including chunked requests."""
from threading import BoundedSemaphore

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.config import settings


class UploadLimits:
    def __init__(self, app):
        self.app = app
        self.slots = BoundedSemaphore(4)

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope["method"] != "POST"
                or not scope["path"].startswith("/documents/")):
            return await self.app(scope, receive, send)
        remaining = settings.max_upload_size_mb * 1024**2 + 65536
        size = dict(scope["headers"]).get(b"content-length", b"0")
        if not size.isdigit() or len(size) > 16 or int(size) > remaining:
            return await JSONResponse({"detail": "Upload too large."}, 413)(scope, receive, send)
        if not self.slots.acquire(blocking=False):
            return await JSONResponse({"detail": "Uploads busy. Retry later."}, 429,
                                      headers={"Retry-After": "10"})(scope, receive, send)

        async def bounded():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "Upload too large.")
            return message

        try:
            await self.app(scope, bounded, send)
        finally:
            self.slots.release()
