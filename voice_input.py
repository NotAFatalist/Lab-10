"""Распознавание речи с микрофона: vosk + pyaudio (лабораторная работа №10, вариант 10).

Модуль отвечает только за голосовой ввод: загрузку офлайн-модели vosk,
открытие аудиопотока через pyaudio и выдачу распознанных фраз. Если pyaudio
не установлен, модели нет или микрофон недоступен, выбрасывается
:class:`VoiceInputError` с понятным русским текстом — программа не падает,
а предлагает текстовый режим.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Iterator, Optional, Union

# Логгер модуля.
LOGGER = logging.getLogger(__name__)

# Модель vosk ожидает моно-звук 16 кГц в формате 16 бит.
SAMPLE_RATE = 16000

# Размер блока чтения в кадрах: 4000 кадров — примерно 0.25 секунды звука.
CHUNK_SIZE = 4000

# Папка с моделью по умолчанию — рядом с этим файлом (как в примере main1.py).
DEFAULT_MODEL_DIR = Path(__file__).resolve().parent / "model"

# Тип пути к модели: строка или Path.
ModelPath = Union[str, Path]


class VoiceInputError(RuntimeError):
    """Голосовой ввод недоступен: нет pyaudio, модели или микрофона."""


def check_voice_ready(model_path: ModelPath = DEFAULT_MODEL_DIR) -> None:
    """Проверяет готовность голосового ввода, ничего не открывая.

    Проверяются только зависимости и наличие папки модели — микрофон не
    активируется, поэтому функцию безопасно вызывать в демонстрации.

    :param model_path: путь к папке с распакованной моделью vosk.
    :raises VoiceInputError: с объяснением, чего не хватает и что делать.
    """
    # Проверяем наличие pyaudio: без него работать с микрофоном нельзя.
    try:
        import pyaudio  # noqa: F401 — импорт нужен только для проверки
    except ImportError as error:
        raise VoiceInputError(
            "Модуль pyaudio не установлен, поэтому микрофон недоступен. "
            "Установите его командой «python -m pip install pyaudio» "
            "(если сборка не проходит — «python -m pip install pipwin», затем «pipwin install pyaudio»). "
            "Пока можно работать без микрофона: python assistant.py --text"
        ) from error

    # Проверяем, что папка модели vosk существует.
    if not Path(model_path).is_dir():
        raise VoiceInputError(
            f"Не найдена папка модели vosk: {Path(model_path).resolve()}. "
            "Скачайте модель (например, vosk-model-small-ru-0.22) с https://alphacephei.com/vosk/models, "
            "распакуйте её и укажите путь через --model. "
            "Пока можно работать без микрофона: python assistant.py --text"
        )


class VoiceRecognizer:
    """Потоковое распознавание речи с микрофона.

    :param model_path: путь к папке модели vosk.
    :param sample_rate: частота дискретизации (модели vosk рассчитаны на 16000 Гц).
    """

    def __init__(self, model_path: ModelPath = DEFAULT_MODEL_DIR, sample_rate: int = SAMPLE_RATE) -> None:
        # Проверяем окружение ещё до открытия микрофона.
        check_voice_ready(model_path)

        # Импорт vosk делаем здесь, чтобы ошибка импорта не ломала текстовый режим.
        import vosk

        # Сохраняем параметры распознавания.
        self._vosk = vosk
        self._model_path = Path(model_path)
        self._sample_rate = sample_rate

        # Эти поля заполняются в open(): модель, распознаватель, аудиопоток.
        self._model: Optional[object] = None
        self._recognizer: Optional[object] = None
        self._audio: Optional[object] = None
        self._stream: Optional[object] = None

    def open(self) -> None:
        """Загружает модель vosk и открывает аудиопоток микрофона.

        :raises VoiceInputError: если модель не загрузилась или микрофон занят.
        """
        # Загружаем модель: операция небыстрая, поэтому выносим в отдельный метод.
        try:
            self._model = self._vosk.Model(str(self._model_path))
        except Exception as error:  # noqa: BLE001 — модель может быть битой или несовместимой
            raise VoiceInputError(
                f"Не удалось загрузить модель vosk из «{self._model_path}»: {error}. "
                "Проверьте, что папка распакована полностью (внутри должны быть файлы модели)."
            ) from error

        # Создаём распознаватель, который принимает звук 16 кГц.
        self._recognizer = self._vosk.KaldiRecognizer(self._model, self._sample_rate)

        # Импортируем pyaudio здесь же: без него микрофон не открыть.
        import pyaudio

        # Открываем моно-поток 16 бит: именно такой формат понимает vosk.
        try:
            self._audio = pyaudio.PyAudio()
            self._stream = self._audio.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=self._sample_rate,
                input=True,
                frames_per_buffer=CHUNK_SIZE,
            )
        except Exception as error:  # noqa: BLE001 — устройство ввода может отсутствовать
            # Освобождаем частично открытые ресурсы и объясняем проблему.
            self.close()
            raise VoiceInputError(
                f"Не удалось открыть микрофон: {error}. "
                "Проверьте, что микрофон подключён и разрешён в настройках системы."
            ) from error

        LOGGER.info("Голосовой ввод готов: модель «%s».", self._model_path.name)

    def listen(self) -> Iterator[str]:
        """Слушает микрофон и выдаёт распознанные фразы.

        :raises VoiceInputError: если поток не открыт или чтение с микрофона не удалось.
        :return: генератор распознанных строк (пустые результаты пропускаются).
        """
        # Проверяем, что open() был вызван.
        if self._recognizer is None or self._stream is None:
            raise VoiceInputError("Аудиопоток не открыт: сначала вызовите open().")

        # Бесконечно читаем звук блоками, пока поток не закроют.
        while True:
            try:
                data = self._stream.read(CHUNK_SIZE, exception_on_overflow=False)
            except Exception as error:  # noqa: BLE001 — микрофон могли отключить
                raise VoiceInputError(f"Ошибка чтения с микрофона: {error}") from error

            # AcceptWaveform возвращает True, когда распознана законченная фраза.
            if self._recognizer.AcceptWaveform(data):
                # vosk отдаёт результат в формате JSON, достаём поле text.
                text = json.loads(self._recognizer.Result()).get("text", "").strip()
                # Пустые результаты (тишина, шум) не отдаём наружу.
                if text:
                    yield text

    def close(self) -> None:
        """Закрывает аудиопоток и освобождает устройство."""
        # Останавливаем и закрываем поток, если он был открыт.
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception as error:  # noqa: BLE001 — при закрытии это не критично
                LOGGER.debug("Ошибка закрытия аудиопотока: %s", error)
            self._stream = None

        # Освобождаем объект PyAudio (устройство ввода).
        if self._audio is not None:
            try:
                self._audio.terminate()
            except Exception as error:  # noqa: BLE001 — при закрытии это не критично
                LOGGER.debug("Ошибка освобождения PyAudio: %s", error)
            self._audio = None
