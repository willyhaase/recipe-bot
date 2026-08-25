"""Форматування рецептів та безпечна відправка повідомлень."""
import logging
import re

from telegram import Message
from telegram.constants import ParseMode
from telegram.error import BadRequest

logger = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 4000


def format_recipe(recipe: dict) -> str:
    title = recipe.get("title", "Без назви")
    ready_in = recipe.get("readyInMinutes", "?")
    servings = recipe.get("servings", "?")
    source = recipe.get("sourceUrl", "")

    ingredients = recipe.get("extendedIngredients", [])
    ing_lines = [f"• {i.get('original', '')}" for i in ingredients[:20]]
    ing_text = "\n".join(ing_lines) if ing_lines else "_немає даних_"

    instructions_raw = recipe.get("instructions", "") or ""
    instructions_clean = re.sub(r"<[^>]+>", "", instructions_raw).strip()
    if len(instructions_clean) > 1500:
        instructions_clean = instructions_clean[:1500] + "…"
    if not instructions_clean:
        instructions_clean = "_інструкції недоступні_"

    text = (
        f"🍽 *{title}*\n\n"
        f"⏱ Час: {ready_in} хв  |  👥 Порцій: {servings}\n\n"
        f"*Інгредієнти:*\n{ing_text}\n\n"
        f"*Приготування:*\n{instructions_clean}\n"
    )
    if source:
        text += f"\n[📎 Повний рецепт]({source})"
    return text


def trim(text: str, limit: int = MAX_MESSAGE_LEN) -> str:
    """Обрізає текст до ліміту Telegram."""
    if len(text) <= limit:
        return text
    return text[: limit - 30] + "\n\n_...текст скорочено_"


async def safe_reply(message: Message, text: str, **kwargs) -> Message:
    """Відповідає з Markdown, а при помилці розмітки — звичайним текстом.

    Перекладені назви страв та відповіді AI можуть містити символи,
    які ламають Markdown, — у групі це не має «з'їдати» відповідь.
    """
    text = trim(text)
    try:
        return await message.reply_text(text, parse_mode=ParseMode.MARKDOWN, **kwargs)
    except BadRequest as e:
        logger.warning(f"Markdown parse failed, fallback to plain text: {e}")
        return await message.reply_text(text, **kwargs)
