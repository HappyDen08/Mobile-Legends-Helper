import asyncio
import base64
import io

from openai import AsyncOpenAI

from app.config import settings

# Target resolution for vision requests.
# MLBB screenshots are typically 1280×720 or 1920×1080.
# We normalize to 1280px wide — enough detail for GPT-4o Vision, keeps payload small.
_VISION_MAX_WIDTH = 1280
_VISION_MAX_HEIGHT = 720


def _normalize_image(image_bytes: bytes) -> bytes:
    """Resize image to max _VISION_MAX_WIDTH × _VISION_MAX_HEIGHT, keep aspect ratio."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("RGB")

        w, h = img.size
        scale = min(_VISION_MAX_WIDTH / w, _VISION_MAX_HEIGHT / h, 1.0)
        if scale < 1.0:
            new_w, new_h = int(w * scale), int(h * scale)
            img = img.resize((new_w, new_h), Image.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        return buf.getvalue()
    except Exception:
        # If PIL not available or image unreadable — send as-is
        return image_bytes

_client: AsyncOpenAI | None = None
_semaphore: asyncio.Semaphore | None = None


def get_openai_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.openai_api_key)
    return _client


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(settings.openai_max_concurrent)
    return _semaphore


async def vision_request(
    system_prompt: str,
    image_bytes: bytes,
    model: str | None = None,
    max_tokens: int = 1024,
) -> str:
    client = get_openai_client()
    image_bytes = _normalize_image(image_bytes)
    b64 = base64.b64encode(image_bytes).decode("utf-8")

    async with _get_semaphore():
        response = await client.chat.completions.create(
            model=model or settings.openai_model,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        }
                    ],
                },
            ],
        )
    return response.choices[0].message.content


async def text_request(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    max_tokens: int = 2048,
) -> str:
    client = get_openai_client()

    async with _get_semaphore():
        response = await client.chat.completions.create(
            model=model or settings.openai_model,
            max_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
    return response.choices[0].message.content
