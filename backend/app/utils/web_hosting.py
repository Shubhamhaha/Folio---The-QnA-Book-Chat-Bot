"""Serve the built frontend without returning SPA HTML for API or asset errors."""

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles


SPA_SECTIONS = {"account", "ask", "books", "discover", "read"}


class FolioWeb(StaticFiles):
    async def get_response(self, path, scope):
        url_path = path.replace("\\", "/")
        if url_path == "api" or url_path.startswith("api/"):
            raise HTTPException(404)
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            section = url_path.partition("/")[0]
            if (exc.status_code != 404 or scope["method"] not in {"GET", "HEAD"}
                    or section not in SPA_SECTIONS):
                raise
            return await super().get_response("index.html", scope)
