import os
from aiohttp import web
from server import PromptServer

from .file_explorer import FileExplorer, FileExplorerImageSplitter, FileExplorerGetImageByIndex, FileExplorerGetPathByIndex

WEB_DIRECTORY = "./web"

NODE_CLASS_MAPPINGS = {
    "FileExplorer": FileExplorer,
    "FileExplorerImageSplitter": FileExplorerImageSplitter,
    "FileExplorerGetImageByIndex": FileExplorerGetImageByIndex,
    "FileExplorerGetPathByIndex": FileExplorerGetPathByIndex,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "FileExplorer": "File Explorer",
    "FileExplorerImageSplitter": "File Explorer (Image Splitter)",
    "FileExplorerGetImageByIndex": "File Explorer (Get Image by Index)",
    "FileExplorerGetPathByIndex": "File Explorer (Get Path by Index)",
}

# Keep route registration here so the node module stays importable in tests.
_routes_registered = False

def _register_routes():
    global _routes_registered
    if _routes_registered:
        return
    routes = PromptServer.instance.routes

    @routes.get("/file_explorer/list")
    async def file_explorer_list(request):
        from .utils import list_directory
        path = request.query.get("path", "")
        file_type = request.query.get("file_type", "All files")
        sort_by = request.query.get("sort_by", "Filename (ascending)")
        try:
            return web.json_response(list_directory(path, file_type, sort_by))
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    @routes.get("/file_explorer/tree")
    async def file_explorer_tree(request):
        from .utils import list_directories, filesystem_roots
        path = request.query.get("path", "")
        try:
            if not path:
                return web.json_response({"directories": filesystem_roots()})
            return web.json_response({"directories": list_directories(path)})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    @routes.get("/file_explorer/thumbnail")
    async def file_explorer_thumbnail(request):
        from .utils import make_thumbnail
        path = request.query.get("path", "")
        try:
            data, content_type = make_thumbnail(path)
            return web.Response(body=data, content_type=content_type,
                                headers={"Cache-Control": "private, max-age=3600"})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=404)

    _routes_registered = True

try:
    _register_routes()
except Exception as exc:
    # ComfyUI may import custom nodes before PromptServer is ready.
    print(f"[FileExplorer] Route registration deferred: {exc}")
