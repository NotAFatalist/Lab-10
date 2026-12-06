"""Разбор и выполнение команд ассистента (лабораторная работа №10, вариант 10).

Модуль не знает, откуда пришла фраза — из микрофона или с клавиатуры:
он получает строку, нормализует её (регистр, пунктуация, «ё») и определяет
команду по ключевым словам. Команды варианта 10:

* «факт» — получить случайный математический факт с numbersapi.com;
* «следующий» — сгенерировать новый факт (заменить текущий);
* «прочитать» — повторить текущий факт вслух;
* «записать» — дописать текущий факт в конец файла фактов;
* «удалить» — стереть последний записанный факт из файла.

Дополнительно поддерживаются «помощь» и «выход», а также обрабатываются
ошибки: нераспознанная команда, ошибка сетевого запроса, пустой файл.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional, Sequence

from facts_storage import FactStorage, FactStorageError
from math_facts import FactSource, FactSourceError

# Логгер модуля: подробности разбора команд пишутся в stderr.
LOGGER = logging.getLogger(__name__)

# Текст подсказки по командам: и произносится, и печатается.
HELP_TEXT = (
    "Я умею: «факт» — получить случайный математический факт; "
    "«следующий» — сгенерировать новый факт; "
    "«прочитать» — повторить текущий факт; "
    "«записать» — дописать факт в конец файла; "
    "«удалить» — стереть последнюю запись из файла; "
    "«выход» — завершить работу."
)

# Слова завершения работы: любое из них останавливает ассистента.
_EXIT_WORDS: Sequence[str] = ("выход", "стоп", "закрыть", "хватит", "пока", "quit", "exit")

# Слова запроса подсказки.
_HELP_WORDS: Sequence[str] = ("помощь", "команды", "справка", "что ты умеешь")

# Слова запроса нового факта (команда «следующий» варианта 10).
_NEXT_WORDS: Sequence[str] = ("следующий", "следующая", "новый", "дальше")

# Слова повторного чтения текущего факта (команда «прочитать»).
_READ_WORDS: Sequence[str] = ("прочитать", "прочитай", "прочти", "зачитать", "повтори")

# Слова записи факта в файл (команда «записать»).
_WRITE_WORDS: Sequence[str] = ("записать", "запиши", "сохранить", "сохрани")

# Слова удаления последней записи (команда «удалить»).
_DELETE_WORDS: Sequence[str] = ("удалить", "удали", "стереть", "сотри")

# Слова первичного запроса факта (команда «факт»).
_FACT_WORDS: Sequence[str] = ("факт", "факты")

# Регулярное выражение для удаления знаков препинания из распознанной фразы.
_PUNCTUATION_PATTERN = re.compile(r"[^\w\s]+", flags=re.UNICODE)

# Регулярное выражение для схлопывания повторяющихся пробелов.
_SPACES_PATTERN = re.compile(r"\s+", flags=re.UNICODE)


def normalize_phrase(phrase: str) -> str:
    """Приводит фразу к виду, удобному для поиска ключевых слов.

    :param phrase: исходная фраза (после распознавания речи или ввода с клавиатуры).
    :return: строка в нижнем регистре без пунктуации и лишних пробелов.
    """
    # Приводим текст к нижнему регистру и заменяем «ё» на «е» для единообразия.
    normalized = phrase.lower().replace("ё", "е")

    # Заменяем все знаки препинания пробелами, чтобы «факт!» стало «факт».
    normalized = _PUNCTUATION_PATTERN.sub(" ", normalized)

    # Схлопываем повторяющиеся пробелы и убираем их по краям.
    return _SPACES_PATTERN.sub(" ", normalized).strip()


def contains_phrase(normalized: str, phrase: str) -> bool:
    """Проверяет, встречается ли фраза целиком (как отдельные слова).

    :param normalized: нормализованный текст запроса.
    :param phrase: искомое слово или словосочетание.
    :return: True, если фраза найдена с учётом границ слов.
    """
    # Ищем фразу с проверкой границ: «факт» не должен находиться внутри «фактор».
    pattern = rf"(?<!\w){re.escape(phrase)}(?!\w)"
    return re.search(pattern, normalized) is not None


def contains_any(normalized: str, words: Sequence[str]) -> bool:
    """Проверяет, встречается ли хотя бы одно слово из списка.

    :param normalized: нормализованный текст запроса.
    :param words: список слов-триггеров.
    :return: True, если найден хотя бы один триггер.
    """
    # Перебираем триггеры и останавливаемся на первом совпадении.
    return any(contains_phrase(normalized, word) for word in words)


@dataclass
class CommandResult:
    """Результат выполнения одной команды.

    :param reply: текст ответа ассистента (его нужно показать и озвучить).
    :param exit_requested: True, если пользователь попросил завершить работу.
    """

    reply: str
    exit_requested: bool = False


class CommandRouter:
    """Определяет команду по фразе и выполняет её.

    :param fact_source: источник фактов (numbersapi.com или локальный набор).
    :param storage: хранилище записанных фактов в файле.
    """

    def __init__(self, fact_source: FactSource, storage: FactStorage) -> None:
        # Источник фактов и файловое хранилище передаются извне (внедрение зависимостей).
        self._fact_source = fact_source
        self._storage = storage
        # Текущий факт: нужен командам «прочитать» и «записать».
        self._current_fact: Optional[str] = None

    @property
    def current_fact(self) -> Optional[str]:
        """Текущий факт или None, если он ещё не получен."""
        return self._current_fact

    def handle(self, phrase: str) -> CommandResult:
        """Разбирает фразу и выполняет соответствующую команду.

        :param phrase: распознанная или введённая фраза.
        :return: ответ ассистента и признак завершения работы.
        """
        # Нормализуем фразу: так команды распознаются независимо от регистра и знаков.
        normalized = normalize_phrase(phrase)
        LOGGER.debug("Разбор фразы: %r -> %r", phrase, normalized)

        # Пустой ввод (тишина в микрофоне или пустая строка) — это тоже ошибка распознавания.
        if not normalized:
            return CommandResult("Не расслышал команду: фраза пустая. Повторите, пожалуйста.")

        # Завершение работы проверяем первым: «закрыть» не должно уходить в другие команды.
        if contains_any(normalized, _EXIT_WORDS):
            return CommandResult("До свидания! Хорошего дня.", exit_requested=True)

        # Подсказка по командам.
        if contains_any(normalized, _HELP_WORDS):
            return CommandResult(HELP_TEXT)

        # «Следующий» — сгенерировать новый факт.
        if contains_any(normalized, _NEXT_WORDS):
            return self._fetch_new_fact()

        # «Прочитать» — повторить текущий факт.
        if contains_any(normalized, _READ_WORDS):
            return self._read_current_fact()

        # «Записать» — дописать текущий факт в файл.
        if contains_any(normalized, _WRITE_WORDS):
            return self._write_current_fact()

        # «Удалить» — стереть последнюю запись из файла.
        if contains_any(normalized, _DELETE_WORDS):
            return self._delete_last_fact()

        # «Факт» — первичное получение факта.
        if contains_any(normalized, _FACT_WORDS):
            return self._fetch_new_fact()

        # Ни одна команда не подошла — обрабатываем как ошибку распознавания.
        return CommandResult(
            f"Не понял команду «{phrase.strip()}». Скажите «помощь», чтобы услышать список команд."
        )

    def _fetch_new_fact(self) -> CommandResult:
        """Запрашивает новый факт у источника и запоминает его.

        :return: ответ с текстом факта или сообщением об ошибке запроса.
        """
        # Пытаемся получить факт; любые проблемы источника превращаем в ответ-ошибку.
        try:
            fact = self._fact_source.fetch_fact()
        except FactSourceError as error:
            LOGGER.warning("Ошибка источника фактов: %s", error)
            return CommandResult(f"Не удалось получить факт. {error}")

        # Запоминаем факт, чтобы «прочитать» и «записать» работали с ним.
        self._current_fact = fact
        return CommandResult(f"Вот математический факт {self._fact_source.description}: {fact}")

    def _read_current_fact(self) -> CommandResult:
        """Повторяет текущий факт.

        :return: ответ с текущим фактом или подсказкой, что факта ещё нет.
        """
        # Если факт не получали, объясняем, что делать.
        if self._current_fact is None:
            return CommandResult("Пока нет факта для чтения. Сначала скажите «факт».")

        # Возвращаем сохранённый факт повторно.
        return CommandResult(f"Повторяю: {self._current_fact}")

    def _write_current_fact(self) -> CommandResult:
        """Дописывает текущий факт в конец файла.

        :return: сообщение об успешной записи или об ошибке.
        """
        # Записывать нечего, если факт ещё не получен.
        if self._current_fact is None:
            return CommandResult("Пока нечего записывать. Сначала скажите «факт».")

        # Пытаемся дописать факт в файл и сообщаем количество записей.
        try:
            total = self._storage.append(self._current_fact)
        except FactStorageError as error:
            LOGGER.warning("Ошибка записи факта: %s", error)
            return CommandResult(f"Не удалось записать факт. {error}")

        return CommandResult(
            f"Записал факт в файл «{self._storage.path.name}». Всего записей: {total}."
        )

    def _delete_last_fact(self) -> CommandResult:
        """Удаляет последний записанный факт из файла.

        :return: сообщение об удалении или об ошибке (например, файл пуст).
        """
        # Пытаемся удалить последнюю строку; пустой файл — понятная ошибка.
        try:
            removed = self._storage.delete_last()
        except FactStorageError as error:
            LOGGER.warning("Ошибка удаления факта: %s", error)
            return CommandResult(f"Не удалось удалить запись. {error}")

        return CommandResult(
            f"Удалил последнюю запись из файла «{self._storage.path.name}»: {removed}"
        )
