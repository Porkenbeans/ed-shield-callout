"""Generate the new app's original ship icon; never reuse the reserved shield icon."""
from pathlib import Path

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1]
image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((2, 2, 254, 254), radius=53, fill="#101e29", outline="#29434d", width=3)
draw.polygon([(128, 34), (221, 204), (147, 170), (128, 220), (109, 170), (35, 204)],
             fill="#1a4147", outline="#8ce9d9", width=5)
draw.line([(128, 36), (128, 169), (77, 139)], fill="#8ce9d9", width=4)
draw.line([(128, 169), (179, 139)], fill="#8ce9d9", width=4)
image.save(root / "ship-monitor.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
