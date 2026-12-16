"""容器入口。在本地 API 路由之后提供同源的模拟器静态文件。"""

from pathlib import Path

from fastapi.staticfiles import StaticFiles

from .api import app

dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
app.mount("/", StaticFiles(directory=dist, html=True), name="simulator")
