"""由燕山大学校徽（VI 素材）生成应用图标 icon.ico 与 logo.png。"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
src = Image.open(ROOT / "assets" / "ysu_emblem.png").convert("RGBA")
canvas = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
emblem = src.resize((248, 248), Image.LANCZOS)
canvas.paste(emblem, ((256 - 248) // 2, (256 - 248) // 2), emblem)
canvas.save(ROOT / "assets" / "icon.ico", format="ICO",
            sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
canvas.resize((128, 128), Image.LANCZOS).save(ROOT / "assets" / "logo.png")
print("icon generated from YSU emblem:", canvas.size)
