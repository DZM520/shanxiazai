# -*- coding: utf-8 -*-
"""从 assets/icon_256.webp.b64 还原应用图标资源（仓库以纯文本保存图标，方便无二进制上传）。

输出：
    assets/app.ico      16–256 多尺寸 Windows 图标
    assets/icon.png     256×256 图标
    assets/app_256.png  256×256 图标
    static/logo.png     页面左上角 Logo

用法：
    python tools/make_icon.py
"""
import base64
import io
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_B64 = ROOT / "assets" / "icon_256.webp.b64"


def load_source() -> Image.Image:
    raw = base64.b64decode(SRC_B64.read_text(encoding="ascii"))
    return Image.open(io.BytesIO(raw)).convert("RGBA")


def main() -> None:
    src = load_source()
    if src.size != (256, 256):
        src = src.resize((256, 256), Image.Resampling.LANCZOS)
    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    src.save(assets / "icon.png")
    src.save(assets / "app_256.png")
    (ROOT / "static").mkdir(parents=True, exist_ok=True)
    src.save(ROOT / "static" / "logo.png")
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    src.save(assets / "app.ico", format="ICO", sizes=sizes)
    print("ok:", assets / "app.ico", (assets / "app.ico").stat().st_size, "bytes")


if __name__ == "__main__":
    main()