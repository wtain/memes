"""decode_image: OpenCV first, Pillow as the second try (a GIF is not read by every OpenCV build)."""
import io

import numpy as np
from PIL import Image

from batch.extract_text_from_memes import decode_image


def _bytes(fmt: str, frames: int = 1) -> bytes:
    images = [Image.new("RGB", (8, 6), (200 - 50 * i, 10, 10)) for i in range(frames)]
    out = io.BytesIO()
    images[0].save(out, format=fmt, save_all=frames > 1, append_images=images[1:])
    return out.getvalue()


def test_png_is_read():
    img = decode_image(_bytes("PNG"))
    assert img.shape == (6, 8, 3)


def test_animated_gif_gives_first_frame_as_bgr(monkeypatch):
    import batch.extract_text_from_memes as module
    monkeypatch.setattr(module.cv2, "imdecode", lambda *a, **k: None)  # a build without GIF support
    img = decode_image(_bytes("GIF", frames=3))
    assert img.shape == (6, 8, 3)
    assert int(img[0, 0, 2]) > 150 and int(img[0, 0, 0]) < 50  # red stays red in BGR order


def test_garbage_is_none():
    assert decode_image(b"not an image") is None
