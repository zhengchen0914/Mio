"""make_icon.py — 把 ComfyUI 原图处理成应用图标：圆角外透明 + 多尺寸 ico。"""
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
RAW = HERE / "mio_icon_raw.png"
PNG = HERE / "mio_icon.png"
ICO = HERE / "mio_icon.ico"


def main() -> None:
    im = Image.open(RAW).convert("RGBA")
    a = np.array(im)
    # 圆角_tile_外是纯白角料；从四角泛洪填充近白像素置透明。
    # tile 底色约 (241,243,247)，低于阈值 249，不会误伤图标内部。
    white = (a[:, :, 0] >= 249) & (a[:, :, 1] >= 249) & (a[:, :, 2] >= 249)
    h, w = white.shape
    seen = np.zeros_like(white)
    dq = deque()
    for seed in [(0, 0), (0, w - 1), (h - 1, 0), (h - 1, w - 1)]:
        if white[seed] and not seen[seed]:
            seen[seed] = True
            dq.append(seed)
    while dq:
        y, x = dq.popleft()
        for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if 0 <= ny < h and 0 <= nx < w and white[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                dq.append((ny, nx))
    a[seen, 3] = 0
    out = Image.fromarray(a)
    out.save(PNG)
    out.save(ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    # 小尺寸可读性预览：深色（任务栏）背景条
    sizes = [16, 24, 32, 48, 64, 96]
    strip = Image.new("RGBA", (640, 128), (27, 31, 39, 255))
    x = 24
    for s in sizes:
        thumb = out.resize((s, s), Image.LANCZOS)
        strip.paste(thumb, (x, (128 - s) // 2), thumb)
        x += s + 32
    strip.convert("RGB").save(HERE / "icon_preview.png")
    print(f"transparent corner pixels: {int(seen.sum()):,}")
    print(f"saved {PNG.name} ({PNG.stat().st_size:,} B)")
    print(f"saved {ICO.name} ({ICO.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
