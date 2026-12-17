"""
Мультимодальность ПРИ ЗАПРОСЕ (вторая точка): пользователь грузит
скриншот экрана со статусом → vision читает → текст сворачивается в поисковый запрос к
документации. Та же модель, что на индексации (Claude Sonnet, ADR-010).
"""

import base64
import mimetypes
from pathlib import Path

from anthropic import Anthropic

from .config import VISION_MODEL

_PROMPT = (
    "Это скриншот экрана мобильного приложения оператора связи. Извлеки кратко всё "
    "значимое для поиска по продуктовой документации: заголовок экрана, статус/состояние "
    "заказа, коды и сообщения об ошибках, видимые поля и кнопки. Только факты с экрана, "
    "без догадок. Если на экране нет смысловой информации — ответь 'нет данных'."
)


def describe_screenshot(path):
    """Путь к изображению → текстовое описание (для подмешивания в запрос)."""
    raw = Path(path).read_bytes()
    media = mimetypes.guess_type(str(path))[0] or "image/png"
    data = base64.standard_b64encode(raw).decode()
    msg = Anthropic().messages.create(
        model=VISION_MODEL, max_tokens=500,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}},
            {"type": "text", "text": _PROMPT},
        ]}],
    )
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
