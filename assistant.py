"""Лабораторная работа №10 «Голосовой ассистент».

Вариант 10 (студент: Дейнекин Эльдар). Тема — математические факты с сайта
http://numbersapi.com/random/math.

Что реализовано
---------------
* распознавание речи с микрофона: библиотека vosk (офлайн-модель) + pyaudio;
* синтез ответов: pyttsx3 (на Windows — драйвер sapi5);
* команды варианта 10: «факт», «следующий», «прочитать», «записать», «удалить»;
* обработка ошибок: нераспознанная команда, ошибка сетевого запроса (таймаут,
  HTTP-статус, нет соединения), отсутствие pyaudio/модели/микрофона, пустой файл
  фактов, ошибки записи на диск;
* текстовый режим (``--text``) и демонстрация (``--demo``): позволяют прогнать
  всю логику разбора и выполнения команд без микрофона и без pyaudio.

Структура проекта
-----------------
* ``assistant.py`` — точка входа, режимы работы (голос, текст, демо), CLI;
* ``speech.py`` — озвучивание ответов через pyttsx3;
* ``voice_input.py`` — распознавание речи (vosk + pyaudio), проверка окружения;
* ``math_facts.py`` — источники фактов: numbersapi.com и локальный набор;
* ``facts_storage.py`` — файл фактов: дописать, удалить последний, прочитать;
* ``commands.py`` — разбор фразы на команду и её выполнение.

Как запускать
-------------
::

    python -m pip install -r requirements.txt   # установка зависимостей

    python assistant.py            # авто: голосовой режим, если доступен, иначе текстовый
    python assistant.py --voice    # голосовой режим (нужны pyaudio, микрофон, модель vosk)
    python assistant.py --text     # текстовый режим: команды вводятся с клавиатуры
    python assistant.py --demo     # демонстрация всех команд и обработки ошибок

    python assistant.py --text --offline   # без интернета: локальный набор фактов
    python assistant.py --text --model C:\\vosk\\vosk-model-small-ru-0.22 --mute

Модель vosk по умолчанию ищется в папке ``model`` рядом с этим файлом
(скачать: https://alphacephei.com/vosk/models, например vosk-model-small-ru-0.22).
Файл фактов по умолчанию — ``facts.txt`` рядом с этим файлом.
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from pathlib import Path
from typing import Optional, Sequence

from commands import CommandResult, CommandRouter
from facts_storage import FactStorage
from math_facts import DEFAULT_API_URL, LocalFactBank, NumbersApiSource
from speech import SpeechEngine
from voice_input import DEFAULT_MODEL_DIR, VoiceInputError, VoiceRecognizer, check_voice_ready

# Логгер модуля: сообщения о ходе работы и об ошибках.
LOGGER = logging.getLogger("assistant")

# Файл, в который команда «записать» дописывает факты, а «удалить» — стирает последний.
DEFAULT_FACTS_FILE = Path(__file__).resolve().parent / "facts.txt"

# Приветствие ассистента (печатается и произносится при старте).
GREETING = (
    "Здравствуйте! Я голосовой ассистент по математическим фактам. "
    "Скажите «факт», чтобы получить случайный факт с сайта numbersapi dot com, "
    "«помощь» — чтобы услышать список команд, «выход» — чтобы завершить работу."
)

# Подсказка для текстового режима.
TEXT_MODE_HINT = (
    "Текстовый режим: вводите команды с клавиатуры и нажимайте Enter. "
    "Например: факт, следующий, прочитать, записать, удалить, помощь, выход."
)

# Подсказка для голосового режима.
VOICE_MODE_HINT = (
    "Голосовой режим: говорите команду после паузы, ассистент слушает микрофон. "
    "Скажите «выход», чтобы завершить работу."
)


def _configure_console() -> None:
    """Переключает вывод на UTF-8, чтобы русский текст не превращался в «кракозябры».

    В Windows консоль по умолчанию может использовать cp866/cp1251. Если поток
    не поддерживает смену кодировки (например, IDLE), просто ничего не делаем.
    """
    # На других платформах кодировка обычно уже UTF-8 — вмешиваться не нужно.
    if sys.platform != "win32":
        return

    # Уже UTF-8 — повторная настройка не требуется.
    current_encoding = (sys.stdout.encoding or "").lower().replace("-", "")
    if current_encoding in ("utf8", "utf8mb4"):
        return

    # Пробуем переключить оба стандартных потока; ошибки не критичны.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            # IDLE и некоторые оболочки не поддерживают reconfigure.
            continue


def build_parser() -> argparse.ArgumentParser:
    """Создаёт парсер аргументов командной строки.

    :return: настроенный парсер argparse.
    """
    # Описание программы и примеры запуска показываются в --help.
    parser = argparse.ArgumentParser(
        prog="assistant.py",
        description="Голосовой ассистент «Математические факты» (лаба №10, вариант 10).",
        epilog=(
            "Примеры: python assistant.py --text; python assistant.py --demo; "
            "python assistant.py --voice --model model; "
            "python assistant.py --text --offline --mute"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # Режим работы: авто, только голос, только текст или демонстрация.
    parser.add_argument(
        "--mode",
        choices=("auto", "voice", "text", "demo"),
        default="auto",
        help="режим работы: auto (по умолчанию), voice, text, demo",
    )

    # Короткие флаги режимов: удобнее, чем каждый раз писать --mode.
    shortcuts = parser.add_mutually_exclusive_group()
    shortcuts.add_argument(
        "--text",
        action="store_true",
        help="текстовый режим без микрофона (то же, что --mode text)",
    )
    shortcuts.add_argument(
        "--voice",
        action="store_true",
        help="голосовой режим (то же, что --mode voice)",
    )
    shortcuts.add_argument(
        "--demo",
        action="store_true",
        help="демонстрация всех команд и обработки ошибок (то же, что --mode demo)",
    )

    # Путь к папке с моделью vosk.
    parser.add_argument(
        "--model",
        default=str(DEFAULT_MODEL_DIR),
        help=f"папка с моделью vosk (по умолчанию: {DEFAULT_MODEL_DIR})",
    )

    # Работа без интернета: факты берутся из встроенного набора.
    parser.add_argument(
        "--offline",
        action="store_true",
        help="не обращаться к numbersapi.com, использовать локальный набор фактов",
    )

    # Возможность указать другой адрес API (например, зеркало).
    parser.add_argument(
        "--api-url",
        default=DEFAULT_API_URL,
        help=f"адрес источника фактов (по умолчанию: {DEFAULT_API_URL})",
    )

    # Файл, в который записываются факты.
    parser.add_argument(
        "--facts-file",
        default=str(DEFAULT_FACTS_FILE),
        help=f"файл для команды «записать» (по умолчанию: {DEFAULT_FACTS_FILE.name})",
    )

    # Отключение озвучки: удобно для проверки логики на машине без звука.
    parser.add_argument(
        "--mute",
        action="store_true",
        help="не озвучивать ответы, только выводить их на экран",
    )

    # Скорость речи синтезатора.
    parser.add_argument(
        "--rate",
        type=int,
        default=175,
        help="скорость речи в словах в минуту (по умолчанию 175)",
    )

    # Номер голоса в системном списке.
    parser.add_argument(
        "--voice-index",
        type=int,
        default=None,
        help="номер голоса синтезатора; по умолчанию выбирается русский голос",
    )

    # Подробный лог: помогает при отладке разбора команд и запросов.
    parser.add_argument(
        "--debug",
        action="store_true",
        help="включить подробный журнал работы",
    )

    return parser


def build_fact_source(args: argparse.Namespace):
    """Создаёт источник фактов согласно аргументам запуска.

    :param args: разобранные аргументы командной строки.
    :return: NumbersApiSource (сеть) или LocalFactBank (офлайн).
    """
    # В офлайн-режиме интернет не нужен вообще.
    if args.offline:
        LOGGER.info("Используется локальный набор фактов (--offline).")
        return LocalFactBank()

    # По умолчанию работаем с сайтом из задания варианта.
    return NumbersApiSource(api_url=args.api_url)


def create_speaker(args: argparse.Namespace) -> Optional[SpeechEngine]:
    """Создаёт движок озвучки, если пользователь не отключил звук.

    :param args: разобранные аргументы командной строки.
    :return: SpeechEngine или None, если озвучка отключена/недоступна.
    """
    # Флаг --mute полностью отключает синтез речи.
    if args.mute:
        print("[озвучка отключена флагом --mute] ответы выводятся только на экран.")
        return None

    # Создаём движок и сообщаем, если звук недоступен.
    speaker = SpeechEngine(rate=args.rate, voice_index=args.voice_index)
    if not speaker.available:
        print("[озвучка недоступна] ответы выводятся только на экран.")
    return speaker


class AssistantApp:
    """Приложение ассистента: связывает разбор команд, печать и озвучку.

    :param router: маршрутизатор команд.
    :param speaker: движок озвучки или None (тихий режим).
    """

    def __init__(self, router: CommandRouter, speaker: Optional[SpeechEngine] = None) -> None:
        # Сохраняем зависимости приложения.
        self._router = router
        self._speaker = speaker

    @property
    def router(self) -> CommandRouter:
        """Доступ к маршрутизатору команд (нужен для проверок)."""
        return self._router

    def handle(self, phrase: str) -> CommandResult:
        """Обрабатывает одну фразу: печатает ответ и озвучивает его.

        :param phrase: текст команды (из микрофона или с клавиатуры).
        :return: результат выполнения команды.
        """
        # Разбираем и выполняем команду.
        result = self._router.handle(phrase)

        # Ответ всегда показываем на экране — это основной канал в текстовом режиме.
        print(f"Ассистент: {result.reply}")

        # Если озвучка доступна, произносим тот же текст.
        if self._speaker is not None:
            self._speaker.say(result.reply)

        return result


def run_text_mode(app: AssistantApp) -> int:
    """Запускает интерактивный текстовый режим (ввод команд с клавиатуры).

    Режим нужен, чтобы проверить работу ассистента без микрофона и pyaudio.

    :param app: приложение ассистента.
    :return: код возврата программы.
    """
    # Печатаем приветствие и подсказку по вводу.
    print(GREETING)
    print(TEXT_MODE_HINT)
    print()

    # Читаем команды до явного выхода или конца ввода.
    while True:
        try:
            # В интерактивной консоли показываем приглашение, при перенаправлении
            # ввода (например, из файла) — просто читаем строку и эхом печатаем её.
            if sys.stdin.isatty():
                phrase = input("Вы: ")
            else:
                phrase = input()
                print(f"Вы: {phrase}")
        except EOFError:
            # Конец ввода (например, файл закончился) — корректно завершаемся.
            print("\nАссистент: Ввод завершён. До свидания!")
            return 0
        except KeyboardInterrupt:
            # Ctrl+C — вежливое завершение без трассировки исключения.
            print("\nАссистент: До свидания!")
            return 0

        # Обрабатываем фразу и проверяем, не попросили ли завершить работу.
        result = app.handle(phrase)
        if result.exit_requested:
            return 0


def run_voice_mode(app: AssistantApp, recognizer: VoiceRecognizer) -> int:
    """Запускает голосовой режим: слушает микрофон и выполняет распознанные команды.

    :param app: приложение ассистента.
    :param recognizer: уже открытый распознаватель vosk.
    :return: код возврата программы.
    """
    # Печатаем приветствие и подсказку по голосовому вводу.
    print(GREETING)
    print(VOICE_MODE_HINT)
    print()

    try:
        # listen() — генератор: каждая итерация приносит одну распознанную фразу.
        for phrase in recognizer.listen():
            print(f"Вы: {phrase}")
            result = app.handle(phrase)
            if result.exit_requested:
                return 0
    except VoiceInputError as error:
        # Микрофон отключили или чтение сломалось — предлагаем текстовый режим.
        print(f"[ошибка голосового ввода] {error}")
        print("Переключаюсь в текстовый режим, команды можно вводить с клавиатуры.\n")
        return run_text_mode(app)
    except KeyboardInterrupt:
        # Ctrl+C — корректное завершение.
        print("\nАссистент: До свидания!")
        return 0

    return 0


def _demo_command(app: AssistantApp, phrase: str) -> CommandResult:
    """Печатает демонстрируемую команду и выполняет её.

    :param app: приложение ассистента.
    :param phrase: команда, которую «произносит» пользователь.
    :return: результат выполнения команды.
    """
    # Показываем, что именно «сказал» пользователь, затем ответ ассистента.
    print(f"Вы: {phrase}")
    return app.handle(phrase)


def run_demo(args: argparse.Namespace) -> int:
    """Демонстрирует все команды варианта 10 и обработку ошибок без микрофона.

    Сценарий состоит из трёх фаз: сетевой режим (реальный запрос к numbersapi.com),
    офлайн-режим (локальный набор фактов + запись/удаление в файле) и проверка
    готовности голосового ввода.

    :param args: разобранные аргументы командной строки.
    :return: код возврата программы.
    """
    # Шапка демонстрации.
    print("=" * 78)
    print("ДЕМОНСТРАЦИЯ: лабораторная работа №10, вариант 10 — математические факты")
    print("=" * 78)
    print(f"Источник по заданию: {DEFAULT_API_URL}")
    print("В демонстрации ответы выводятся на экран, озвучка отключена, чтобы не ждать синтеза речи.")
    print()

    # Временная папка: файлы фактов не должны засорять каталог лабораторной.
    with tempfile.TemporaryDirectory(prefix="lab10_demo_") as temp_dir:
        temp_path = Path(temp_dir)

        # --- Фаза 1: настоящий сетевой запрос к numbersapi.com ---
        if args.offline:
            print("--- Фаза 1 пропущена: указан флаг --offline (сеть не используется) ---")
        else:
            print("--- Фаза 1. Сетевой режим: реальный запрос к numbersapi.com ---")
            network_storage = FactStorage(temp_path / "numbersapi_facts.txt")
            network_app = AssistantApp(CommandRouter(NumbersApiSource(args.api_url), network_storage))
            # Пробуем получить факт дважды: так видно и ошибку сети, и работу «следующий».
            for phrase in ("факт", "следующий"):
                _demo_command(network_app, phrase)

        # --- Фаза 2: офлайн-режим, локальный набор фактов ---
        print()
        print("--- Фаза 2. Офлайн-режим: локальный набор фактов ---")
        local_storage = FactStorage(temp_path / "facts.txt")
        local_app = AssistantApp(CommandRouter(LocalFactBank(), local_storage))

        # Получаем факты, повторяем и записываем их в файл.
        for phrase in ("факт", "прочитать", "следующий", "записать", "следующий", "записать"):
            _demo_command(local_app, phrase)

        # Показываем, что реально оказалось в файле.
        print()
        print(f"[проверка файла] «{local_storage.path.name}», записей: {local_storage.count()}")
        for number, fact in enumerate(local_storage.read_all(), start=1):
            print(f"  {number}. {fact}")

        # --- Фаза 2б: удаление записей, повтор, ошибки ---
        print()
        print("--- Фаза 2б. Удаление записей, чтение и обработка ошибок ---")
        for phrase in ("удалить", "удалить", "удалить", "прочитать", "анекдот", "помощь", "выход"):
            result = _demo_command(local_app, phrase)
            if result.exit_requested:
                break

        # --- Фаза 3: проверка голосового ввода без открытия микрофона ---
        print()
        print("--- Фаза 3. Готовность голосового ввода (микрофон не открывается) ---")
        try:
            check_voice_ready(args.model)
            print(f"Голосовой ввод доступен: pyaudio установлен, модель «{args.model}» найдена.")
        except VoiceInputError as error:
            print(f"[голосовой ввод недоступен] {error}")

        # Итог демонстрации.
        print()
        print("Демонстрация завершена. Временные файлы фактов будут удалены:", temp_path)

    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Точка входа программы.

    :param argv: аргументы командной строки (по умолчанию — sys.argv[1:]).
    :return: код возврата программы.
    """
    # Настраиваем кодировку консоли до первого вывода.
    _configure_console()

    # Разбираем аргументы командной строки.
    args = build_parser().parse_args(argv)

    # Определяем режим: короткие флаги --text/--voice/--demo важнее --mode.
    mode = args.mode
    if args.demo:
        mode = "demo"
    elif args.text:
        mode = "text"
    elif args.voice:
        mode = "voice"

    # Настраиваем журналирование: по умолчанию только предупреждения.
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="[%(levelname)s] %(name)s: %(message)s",
    )

    # Режим демонстрации не требует ни микрофона, ни звука.
    if mode == "demo":
        return run_demo(args)

    # Для обычных режимов создаём источник фактов и файловое хранилище.
    source = build_fact_source(args)
    storage = FactStorage(Path(args.facts_file))
    router = CommandRouter(source, storage)

    # Создаём движок озвучки (или работаем молча).
    speaker = create_speaker(args)
    app = AssistantApp(router, speaker)

    try:
        # В режимах auto/voice сначала пробуем голосовой ввод.
        if mode in ("auto", "voice"):
            recognizer = None
            try:
                recognizer = VoiceRecognizer(args.model)
                recognizer.open()
            except VoiceInputError as error:
                # Понятное сообщение вместо падения: подсказываем текстовый режим.
                print(f"[голосовой ввод недоступен] {error}")
                print("Переключаюсь в текстовый режим — команды можно вводить с клавиатуры.\n")
                return run_text_mode(app)

            # Голосовой ввод готов — слушаем микрофон до выхода.
            try:
                return run_voice_mode(app, recognizer)
            finally:
                recognizer.close()

        # Явно запрошен текстовый режим.
        return run_text_mode(app)
    finally:
        # Освобождаем синтезатор речи при любом завершении.
        if speaker is not None:
            speaker.close()


if __name__ == "__main__":
    sys.exit(main())
