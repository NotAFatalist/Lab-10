"""Синтез речи для голосового ассистента (лабораторная работа №10, вариант 10).

Модуль инкапсулирует работу с библиотекой pyttsx3: инициализацию движка,
выбор голоса и произнесение готового текста. Проблемы с драйвером синтеза
не должны останавливать программу: если озвучка недоступна, ответы просто
выводятся на экран.
"""

from __future__ import annotations

import logging
import sys
from typing import List, Optional

# Логгер модуля: предупреждения об озвучке пишутся в stderr через logging.
LOGGER = logging.getLogger(__name__)


class SpeechEngine:
    """Озвучивает ответы ассистента через pyttsx3.

    :param rate: скорость речи в словах в минуту (175 — средний темп).
    :param voice_index: номер голоса в системном списке; None — выбрать автоматически.
    :param enabled: False — движок не создаётся вообще (полезно для тестов).
    """

    def __init__(
        self,
        rate: int = 175,
        voice_index: Optional[int] = None,
        enabled: bool = True,
    ) -> None:
        # Флаг enabled позволяет полностью отключить синтез (тихий режим).
        self.enabled = enabled
        # Ссылка на движок pyttsx3; None означает «озвучка недоступна».
        self._engine: Optional[object] = None

        # Если озвучка выключена пользователем, движок не инициализируем.
        if not enabled:
            return

        # Создаём движок; при неудаче остаёмся в текстовом режиме.
        self._engine = self._create_engine()
        if self._engine is None:
            return

        # Применяем темп речи и выбираем подходящий голос.
        try:
            self._engine.setProperty("rate", rate)
            voice = self._choose_voice(self._engine.getProperty("voices"), voice_index)
            if voice is not None:
                self._engine.setProperty("voice", voice.id)
        except Exception as error:  # noqa: BLE001 — драйвер синтеза ведёт себя непредсказуемо
            LOGGER.warning("Не удалось настроить голос синтезатора: %s", error)

    @staticmethod
    def _create_engine() -> Optional[object]:
        """Создаёт движок pyttsx3 подходящим для платформы драйвером.

        :return: готовый движок или None, если синтез речи недоступен.
        """
        # pyttsx3 может быть не установлен — тогда просто нет озвучки.
        try:
            import pyttsx3
        except ImportError:
            LOGGER.warning("pyttsx3 не установлен, ответы будут только выводиться на экран.")
            return None

        # На Windows используется sapi5, на macOS — nsss, на Linux — espeak.
        driver = {"win32": "sapi5", "darwin": "nsss"}.get(sys.platform, "espeak")
        try:
            return pyttsx3.init(driver)
        except Exception as error:  # noqa: BLE001 — переходим к драйверу по умолчанию
            LOGGER.warning("Драйвер %s недоступен (%s), пробую драйвер по умолчанию.", driver, error)

        # Запасной вариант: драйвер, который pyttsx3 выберет сам.
        try:
            return pyttsx3.init()
        except Exception as error:  # noqa: BLE001 — озвучка не критична для работы
            LOGGER.warning("Синтез речи недоступен: %s", error)
            return None

    @staticmethod
    def _choose_voice(voices: Optional[List[object]], preferred_index: Optional[int]) -> Optional[object]:
        """Выбирает голос: явно указанный, затем русский, иначе первый доступный.

        :param voices: список голосов из pyttsx3.
        :param preferred_index: номер голоса, выбранный пользователем.
        :return: объект голоса или None, если голосов нет.
        """
        # Если голосов нет, настраивать нечего.
        if not voices:
            return None

        # Явно указанный номер имеет приоритет.
        if preferred_index is not None and 0 <= preferred_index < len(voices):
            return voices[preferred_index]

        # Иначе ищем русский голос: ассистент отвечает по-русски.
        for voice in voices:
            marker = f"{getattr(voice, 'id', '')} {getattr(voice, 'name', '')}".lower()
            if "ru-ru" in marker or "russian" in marker:
                return voice

        # Если русского голоса нет, берём первый доступный.
        return voices[0]

    @property
    def available(self) -> bool:
        """True, если синтез речи реально работает."""
        return self._engine is not None

    def say(self, text: str) -> None:
        """Произносит текст вслух.

        :param text: фраза для озвучивания; пустые строки игнорируются.
        """
        # Озвучка недоступна или текст пустой — молча выходим.
        if self._engine is None or not text.strip():
            return

        # Пытаемся произнести фразу, ошибку драйвера только логируем.
        try:
            self._engine.say(text)
            self._engine.runAndWait()
        except Exception as error:  # noqa: BLE001 — речь не должна ломать ассистента
            LOGGER.warning("Не удалось озвучить ответ: %s", error)
            # Отключаем движок, чтобы не ждать таймаут на каждой следующей фразе.
            self._engine = None

    def close(self) -> None:
        """Освобождает ресурсы синтезатора (вызывается при завершении программы)."""
        # Останавливаем движок, если он был создан.
        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception as error:  # noqa: BLE001 — при закрытии это не критично
                LOGGER.debug("Ошибка при остановке синтезатора: %s", error)
            self._engine = None
