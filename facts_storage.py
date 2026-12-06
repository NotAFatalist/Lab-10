"""Хранение записанных фактов в текстовом файле (лабораторная работа №10, вариант 10).

Команды варианта 10 «записать» и «удалить» работают с одним и тем же файлом:
каждый факт хранится отдельной строкой. Класс :class:`FactStorage` прячет
работу с файловой системой и превращает ошибки ввода-вывода в понятные
русские исключения :class:`FactStorageError`.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Sequence, Union

# Тип пути: строка или объект Path.
PathLike = Union[str, Path]


class FactStorageError(RuntimeError):
    """Ошибка работы с файлом фактов: файл недоступен или записей нет."""


class FactStorage:
    """Хранилище фактов в текстовом файле (один факт — одна строка).

    :param path: путь к файлу фактов; файл создаётся при первой записи.
    """

    def __init__(self, path: PathLike) -> None:
        # Приводим путь к Path, чтобы дальше работать с удобным API.
        self._path = Path(path)

    @property
    def path(self) -> Path:
        """Полный путь к файлу фактов."""
        return self._path

    def _read_lines(self) -> List[str]:
        """Читает непустые строки файла.

        :raises FactStorageError: если файл существует, но прочитать его нельзя.
        :return: список фактов в порядке записи.
        """
        # Отсутствующий файл — это нормальная ситуация «записей пока нет».
        if not self._path.exists():
            return []

        # Читаем файл в UTF-8: факты могут быть на русском языке.
        try:
            content = self._path.read_text(encoding="utf-8")
        except OSError as error:
            raise FactStorageError(f"Не удалось прочитать файл «{self._path}»: {error}") from error

        # Разбиваем на строки и отбрасываем пустые, чтобы не считать их фактами.
        return [line.strip() for line in content.splitlines() if line.strip()]

    def _write_lines(self, lines: Sequence[str]) -> None:
        """Полностью перезаписывает файл переданными строками.

        :raises FactStorageError: если записать файл не удалось.
        """
        # Собираем содержимое: каждый факт завершается переводом строки.
        text = "".join(f"{line}\n" for line in lines)

        # Пишем в UTF-8, при необходимости создавая папку.
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(text, encoding="utf-8", newline="\n")
        except OSError as error:
            raise FactStorageError(f"Не удалось записать файл «{self._path}»: {error}") from error

    def append(self, fact: str) -> int:
        """Дописывает факт в конец файла.

        :param fact: текст факта; пустые строки не записываются.
        :raises FactStorageError: если записать файл не удалось.
        :return: общее количество фактов в файле после записи.
        """
        # Пустой факт записывать бессмысленно — считаем это ошибкой вызывающего кода.
        if not fact.strip():
            raise FactStorageError("Нечего записывать: текст факта пуст.")

        # Читаем текущие записи и добавляем новую в конец.
        lines = self._read_lines()
        lines.append(fact.strip())

        # Перезаписываем файл и сообщаем новое количество записей.
        self._write_lines(lines)
        return len(lines)

    def delete_last(self) -> str:
        """Удаляет последнюю запись из файла.

        :raises FactStorageError: если файл пуст или недоступен.
        :return: текст удалённого факта.
        """
        # Читаем записи, чтобы найти последнюю.
        lines = self._read_lines()

        # Удалять нечего — понятное сообщение вместо падения.
        if not lines:
            raise FactStorageError(f"В файле «{self._path.name}» нет записанных фактов — удалять нечего.")

        # Забираем последнюю строку и сохраняем файл заново.
        removed = lines.pop()
        self._write_lines(lines)
        return removed

    def read_all(self) -> List[str]:
        """Возвращает все записанные факты.

        :return: список фактов в порядке записи (пустой, если файла нет).
        """
        # Просто отдаём содержимое файла в виде списка строк.
        return self._read_lines()

    def count(self) -> int:
        """Возвращает количество записанных фактов."""
        # Количество строк и есть количество фактов.
        return len(self._read_lines())
