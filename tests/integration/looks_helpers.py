"""Shared fixtures of the concept-looks tests: images on the unit circle of the first two CLIP dimensions."""
import math
import uuid

from Storage.models import Embedding, Image


def vector(degrees: float) -> list[float]:
    """Unit vector; the cosine distance of two is 1 - cos(angle between them)."""
    vec = [0.0] * 512
    vec[0], vec[1] = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return vec


async def image(session, degrees: float | None = 0.0, status: str = "active") -> Image:
    img = Image(filename=f"{uuid.uuid4()}.jpg", status=status, width=100, height=80)
    session.add(img)
    await session.flush()
    if degrees is not None:
        session.add(Embedding(image_id=img.id, embedding=vector(degrees)))
        await session.flush()
    return img
