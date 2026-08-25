"""Обробники для групових чатів.

У приватному чаті бот працює як покроковий майстер (ConversationHandler).
У групі так не можна: учасників багато, спільний стан і кнопки «на всіх»
тільки заважають. Тому тут окремий, безстанний сценарій — бот відповідає,
коли до нього звертаються, і має кілька команд для швидкого пошуку.
"""
import logging

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity
from telegram.ext import ContextTypes

from clients import claude, spoonacular
from formatting import format_recipe, safe_reply

logger = logging.getLogger(__name__)

# Скільки реплік діалогу зберігати на чат (пари питання-відповідь)
MAX_HISTORY_MESSAGES = 8

# Слова-звертання. Працюють лише якщо в @BotFather вимкнено privacy mode,
# інакше бот просто не побачить ці повідомлення.
TRIGGER_WORDS = ("шеф", "шефе", "кухар", "chef")

GROUP_HELP = (
    "👨‍🍳 *Я AI-шеф у цьому чаті.*\n\n"
    "Просто згадай мене — і я підключуся до обговорення:\n"
    "• `@{username} що приготувати з гарбуза?`\n"
    "• відповідай (reply) на моє повідомлення, щоб продовжити розмову\n\n"
    "*Команди:*\n"
    "• `/ask питання` — запитати AI-шефа\n"
    "• `/recipe назва страви` — знайти рецепт за назвою\n"
    "• `/find курка, картопля` — знайти рецепт за інгредієнтами\n"
    "• `/help` — ця довідка"
)


def _history(context: ContextTypes.DEFAULT_TYPE) -> list:
    return context.chat_data.setdefault("chef_history", [])


def _remember(context: ContextTypes.DEFAULT_TYPE, question: str, answer: str) -> None:
    history = _history(context)
    history.append({"role": "user", "content": question})
    history.append({"role": "assistant", "content": answer})
    del history[:-MAX_HISTORY_MESSAGES]


def _author(update: Update) -> str:
    user = update.effective_user
    return user.first_name or user.username or "Учасник"


def strip_mention(update: Update, username: str) -> tuple[bool, str]:
    """Прибирає @згадку бота з тексту.

    Повертає (чи згадали бота, текст без згадки).
    """
    message = update.effective_message
    text = message.text or message.caption or ""
    entities = message.entities or message.caption_entities or ()
    mentioned = False
    chars = list(text)

    for ent in entities:
        if ent.type != MessageEntity.MENTION:
            continue
        fragment = text[ent.offset:ent.offset + ent.length]
        if fragment.lower() == f"@{username.lower()}":
            mentioned = True
            # Затираємо пробілами, щоб не збити offset наступних entity
            chars[ent.offset:ent.offset + ent.length] = " " * ent.length

    return mentioned, " ".join("".join(chars).split())


def is_addressed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> tuple[bool, str]:
    """Чи звертаються до бота в групі, і що саме питають."""
    message = update.effective_message
    username = context.bot.username or ""

    mentioned, clean = strip_mention(update, username)
    if mentioned:
        return True, clean

    reply_to = message.reply_to_message
    if reply_to and reply_to.from_user and reply_to.from_user.id == context.bot.id:
        return True, clean

    lowered = clean.lower()
    for word in TRIGGER_WORDS:
        if lowered.startswith(word):
            rest = clean[len(word):].lstrip(" ,:!-—")
            return True, rest

    return False, clean


async def _answer_as_chef(update: Update, context: ContextTypes.DEFAULT_TYPE, question: str) -> None:
    message = update.effective_message

    if not question:
        await safe_reply(message, "Слухаю 👨‍🍳 Постав питання — наприклад, «що приготувати з гарбуза?»")
        return

    if context.chat_data.get("busy"):
        return

    context.chat_data["busy"] = True
    try:
        await context.bot.send_chat_action(chat_id=message.chat_id, action="typing")
        prompt = f"{_author(update)}: {question}"
        answer = await claude.ask_in_group(prompt, history=_history(context))
        _remember(context, prompt, answer)
        await safe_reply(message, answer)
    finally:
        context.chat_data["busy"] = False


async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Звичайне повідомлення в групі — відповідаємо лише якщо звертаються до нас."""
    addressed, question = is_addressed(update, context)
    if not addressed:
        return
    await _answer_as_chef(update, context, question)


async def ask_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    question = " ".join(context.args)
    if not question:
        await safe_reply(
            update.effective_message,
            "Напиши питання після команди.\n_Приклад: /ask чим замінити яйця у випічці?_",
        )
        return
    await _answer_as_chef(update, context, question)


def _recipe_keyboard(recipes: list) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(
            f"📖 {r['title'][:40]}" + ("…" if len(r["title"]) > 40 else ""),
            callback_data=f"g_recipe_{r['id']}",
        )]
        for r in recipes
    ]
    return InlineKeyboardMarkup(buttons)


async def _search_and_show(update: Update, context: ContextTypes.DEFAULT_TYPE, mode: str) -> None:
    message = update.effective_message
    query = " ".join(context.args)
    if not query:
        hint = (
            "_Приклад: /find курка, картопля, цибуля_"
            if mode == "ingredients"
            else "_Приклад: /recipe паста карбонара_"
        )
        await safe_reply(message, f"Напиши запит після команди.\n{hint}")
        return

    status = await message.reply_text("🔍 Шукаю рецепти...")
    en_query = await claude.translate_query(query)

    if mode == "ingredients":
        recipes = await spoonacular.search_by_ingredients(en_query, number=5)
    else:
        recipes = await spoonacular.search_by_name(en_query, number=5)

    if not recipes:
        await status.edit_text("😕 Нічого не знайшлося. Спробуйте інший запит.")
        return

    recipes = await claude.translate_titles(recipes)
    await status.delete()
    await safe_reply(
        message,
        f"✅ Знайшов *{len(recipes)}* рецептів за запитом «{query}». Обирайте:",
        reply_markup=_recipe_keyboard(recipes),
    )


async def recipe_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _search_and_show(update, context, mode="name")


async def find_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _search_and_show(update, context, mode="ingredients")


async def recipe_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Кнопка з рецептом у групі.

    Рецепт надсилаємо новим повідомленням, а не редагуємо список:
    у спільному чаті список потрібен і решті учасників.
    """
    query = update.callback_query
    await query.answer()
    recipe_id = int(query.data.removeprefix("g_recipe_"))

    recipe = await spoonacular.get_recipe_details(recipe_id)
    if not recipe:
        await query.message.reply_text("😕 Не вдалося завантажити рецепт.")
        return

    text = await claude.translate_recipe(format_recipe(recipe))
    await safe_reply(query.message, text)


async def group_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await safe_reply(update.effective_message, GROUP_HELP.format(username=context.bot.username))


async def on_added_to_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Привітання, коли бота додали до чату."""
    new_members = update.effective_message.new_chat_members or []
    if not any(member.id == context.bot.id for member in new_members):
        return
    context.chat_data.pop("chef_history", None)
    await safe_reply(update.effective_message, GROUP_HELP.format(username=context.bot.username))
