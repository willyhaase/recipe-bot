"""Спільні клієнти зовнішніх API.

Винесено в окремий модуль, щоб і приватні, і групові обробники
використовували ті самі екземпляри без циклічних імпортів.
"""
import os

from dotenv import load_dotenv

from spoonacular_client import SpoonacularClient
from claude_client import ClaudeClient

load_dotenv()

spoonacular = SpoonacularClient(os.getenv("SPOONACULAR_API_KEY"))
claude = ClaudeClient(os.getenv("ANTHROPIC_API_KEY"))
