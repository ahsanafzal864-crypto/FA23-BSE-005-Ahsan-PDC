"""Create a small set of sample test images in ./sample_data (uses Pillow + numpy)."""
import os
import numpy as np
from PIL import Image, ImageDraw

OUT = "sample_data"
os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(7)
for i in range(24):
    w, h = 1280, 960
    yy, xx = np.mgrid[0:h, 0:w]
    base = np.stack([(xx * (i + 1) / w * 255) % 256, (yy / h * 255), ((xx + yy) * 0.1 * (i + 1)) % 256], -1).astype(np.uint8)
    img = Image.fromarray(base)
    d = ImageDraw.Draw(img)
    for _ in range(25):
        x0, y0 = int(rng.integers(0, w - 100)), int(rng.integers(0, h - 100))
        x1, y1 = x0 + int(rng.integers(30, 250)), y0 + int(rng.integers(30, 250))
        col = tuple(int(c) for c in rng.integers(0, 256, 3))
        (d.ellipse if rng.random() < 0.5 else d.rectangle)([x0, y0, x1, y1], outline=col, width=4)
    img.save(os.path.join(OUT, f"sample_{i:02d}.png"))
print("Wrote 24 sample images to ./sample_data")
