import os
import re
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

os.environ.setdefault("APP_ENV", "production")

from app.main import app


ROOT = Path(__file__).resolve().parents[1]
FRONTENDS = {
    "/recognition": ROOT / "module-recognition" / "dist-production",
    "/synthesis": ROOT / "module-synthesis" / "dist-production",
    "/cnn": ROOT.parent / "net_web" / "dist",
    "/decryption": ROOT / "module-decryption" / "dist",
}
PORTAL_DIST = ROOT / "portal" / "dist-production"
DOWNLOADS = ROOT / "downloads"


class SPAStaticFiles(StaticFiles):
    @staticmethod
    def _apply_cache_header(response, path: str = ""):
        # HTML 入口每次都要校验，避免用户拿到旧版 JS/CSS 引用；
        # 只有 assets/ 下文件名带内容 hash 的资源才可长缓存，
        # 其余（decryption 的手写 js/css 等）一律回源校验，防止改版后拿不到新版。
        normalized = path.lstrip("/")
        hashed_asset = bool(
            re.search(r"assets/.+-[A-Za-z0-9_-]{8,}\.(js|css|woff2?|png|jpe?g|svg|webp)$", normalized)
        )
        content_type = response.headers.get("content-type", "")
        if "text/html" in content_type:
            response.headers["Cache-Control"] = "no-cache"
        elif hashed_asset:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    async def get_response(self, path, scope):
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            response = None
        if (response is None or response.status_code == 404) and (self.directory is not None):
            index = Path(self.directory) / "index.html"
            if index.exists():
                return self._apply_cache_header(FileResponse(index), path)
        if response is None:
            raise HTTPException(status_code=404)
        return self._apply_cache_header(response, path)


missing = [str(path) for path in [*FRONTENDS.values(), PORTAL_DIST] if not path.exists()]
if missing:
    raise RuntimeError("前端尚未构建，请先运行 BuildAIPlatform.bat。缺少：" + ", ".join(missing))


# 访问不带尾斜杠的挂载点（如 /decryption）时，StaticFiles 匹配不到目录，会落到门户的
# SPA 回退，看起来就像"点了入口却回到首页"。这里统一 307 到带斜杠的地址，并保留查询串。
def _mount_redirect(prefix: str):
    async def _redirect(request: Request):
        query = request.url.query
        return RedirectResponse(url=f"{prefix}/{('?' + query) if query else ''}", status_code=307)

    return _redirect


for _prefix in [*FRONTENDS.keys(), "/downloads"]:
    app.add_api_route(
        _prefix,
        _mount_redirect(_prefix),
        methods=["GET"],
        include_in_schema=False,
    )

# 便携包下载：普通静态目录，不做 SPA 回退，避免错误的文件名返回 index.html。
# 少了 zip 不能让整站起不来（下载页会显示"制作中"），所以这里只挂载、不强制。
if DOWNLOADS.exists():
    app.mount("/downloads", StaticFiles(directory=str(DOWNLOADS)), name="downloads")
else:
    print("[warn] 未找到便携包目录 junior-ai-lab/downloads，下载入口将不可用")

for route, directory in FRONTENDS.items():
    app.mount(route, SPAStaticFiles(directory=str(directory), html=True), name=route.strip("/"))


async def disabled_api_documentation():
    raise HTTPException(status_code=404)


for documentation_path in ("/docs", "/redoc", "/openapi.json"):
    app.add_api_route(documentation_path, disabled_api_documentation, include_in_schema=False)

# Must be mounted last: it owns the portal root while existing /api routes keep priority.
app.mount("/", SPAStaticFiles(directory=str(PORTAL_DIST), html=True), name="portal")
