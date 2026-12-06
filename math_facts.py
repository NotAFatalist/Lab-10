"""Источники математических фактов для ассистента (лабораторная работа №10).

Вариант 10 использует сайт http://numbersapi.com/random/math. Модуль содержит:

* :class:`NumbersApiSource` — реальный HTTP-запрос через requests с обработкой
  всех сетевых ошибок (таймаут, обрыв соединения, HTTP-статус, пустой ответ);
* :class:`LocalFactBank` — локальный набор фактов на случай отсутствия сети
  (режим ``--offline``): интерфейс у источника тот же.

Оба класса реализуют протокол :class:`FactSource`, поэтому остальной код
работает с любым источником одинаково.
"""

from __future__ import annotations

import random
from typing import Optional, Protocol, Sequence

import requests

# Адрес источника фактов из задания варианта 10.
DEFAULT_API_URL = "http://numbersapi.com/random/math"

# Таймаут HTTP-запроса в секундах: ждать дольше бессмысленно для голосового ассистента.
DEFAULT_TIMEOUT = 10.0

# Заголовок User-Agent: вежливо представляемся серверу.
USER_AGENT = "Lab10-VoiceAssistant/1.0 (educational project)"


class FactSourceError(RuntimeError):
    """Ошибка получения факта: сеть недоступна, сервер вернул ошибку или пустой ответ.

    Текст исключения уже сформулирован по-русски и пригоден для озвучивания
    пользователю.
    """


class FactSource(Protocol):
    """Протокол источника фактов: любой источник умеет вернуть одну строку факта."""

    name: str

    description: str

    def fetch_fact(self) -> str:
        """Возвращает текст очередного факта."""
        ...


class NumbersApiSource:
    """Источник фактов с сайта numbersapi.com (HTTP-запрос через requests).

    :param api_url: адрес запроса факта; по умолчанию ``http://numbersapi.com/random/math``.
    :param timeout: таймаут запроса в секундах.
    """

    # Человекочитаемое имя источника для сообщений ассистента.
    name = "numbersapi.com"

    # Фраза для ответа ассистента, чтобы текст звучал естественно.
    description = "с сайта numbersapi.com"

    def __init__(self, api_url: str = DEFAULT_API_URL, timeout: float = DEFAULT_TIMEOUT) -> None:
        # Сохраняем адрес и таймаут, чтобы их можно было менять через аргументы запуска.
        self._api_url = api_url
        self._timeout = timeout

    @property
    def api_url(self) -> str:
        """Адрес, с которого берутся факты."""
        return self._api_url

    def fetch_fact(self) -> str:
        """Запрашивает случайный математический факт у numbersapi.com.

        :raises FactSourceError: если сеть недоступна, сервер ответил ошибкой
            или прислал пустой текст.
        :return: текст факта без лишних пробелов по краям.
        """
        # Выполняем GET-запрос с таймаутом: без таймаута программа может зависнуть.
        try:
            response = requests.get(
                self._api_url,
                timeout=self._timeout,
                headers={"User-Agent": USER_AGENT},
            )
            # Превращаем HTTP-статусы 4xx/5xx в исключение, которое обработаем ниже.
            response.raise_for_status()
        except requests.exceptions.Timeout as error:
            # Сервер не ответил за отведённое время.
            raise FactSourceError(
                f"Сервер {self.name} не ответил за {self._timeout:g} секунд. "
                "Проверьте подключение к интернету и повторите команду."
            ) from error
        except requests.exceptions.ConnectionError as error:
            # Нет сети, неверный адрес или сервер недоступен.
            raise FactSourceError(
                f"Не удалось соединиться с {self.name}. "
                "Похоже, интернет недоступен или сайт временно не работает. "
                "Можно запустить ассистента с флагом --offline, тогда факты берутся из локального набора."
            ) from error
        except requests.exceptions.HTTPError as error:
            # Сервер ответил, но кодом ошибки (404, 500 и т.п.).
            status = getattr(error.response, "status_code", "?")
            raise FactSourceError(
                f"Сайт {self.name} ответил ошибкой HTTP {status}. "
                "Попробуйте позже или запустите ассистента с флагом --offline."
            ) from error
        except requests.exceptions.RequestException as error:
            # Любая прочая проблема библиотеки requests (некорректный URL и т.п.).
            raise FactSourceError(f"Ошибка запроса к {self.name}: {error}") from error

        # numbersapi.com возвращает факт обычным текстом, поэтому просто читаем тело.
        fact = response.text.strip()

        # Пустой ответ считаем ошибкой: озвучивать нечего.
        if not fact:
            raise FactSourceError(f"Сайт {self.name} вернул пустой ответ. Попробуйте ещё раз.")

        # Успех: отдаём факт вызывающему коду.
        return fact


# Локальный набор математических фактов: используется без интернета (--offline).
_LOCAL_FACTS: Sequence[str] = (
    "Число 1729 — наименьшее число, которое можно представить суммой двух кубов двумя разными способами.",
    "Сумма углов любого плоского треугольника всегда равна 180 градусам.",
    "Единица не является простым числом: у неё всего один делитель.",
    "Если умножить 1089 на 9, получится 9801 — то же число, записанное наоборот.",
    "Простых чисел бесконечно много: это доказал ещё Евклид более двух тысяч лет назад.",
    "Ноль — единственное число, которое невозможно записать римскими цифрами.",
    "Сумма первых ста натуральных чисел равна 5050.",
    "Число пи иррационально: его нельзя записать конечной десятичной дробью.",
    "Каждое чётное число больше двух можно представить суммой двух простых — это гипотеза Гольдбаха.",
    "Диагональ квадрата со стороной один равна корню из двух — первому открытому иррациональному числу.",
)


class LocalFactBank:
    """Локальный набор фактов: работает без интернета.

    :param rng: генератор случайных чисел; можно передать свой для воспроизводимости.
    """

    # Человекочитаемое имя источника для сообщений ассистента.
    name = "локальный набор фактов"

    # Фраза для ответа ассистента, чтобы текст звучал естественно.
    description = "из локального набора фактов"

    def __init__(self, rng: Optional[random.Random] = None) -> None:
        # Отдельный генератор случайных чисел, чтобы не влиять на глобальный random.
        self._rng = rng or random.Random()

    def fetch_fact(self) -> str:
        """Возвращает случайный факт из встроенного набора.

        :return: текст факта.
        """
        # Выбираем один факт случайным образом.
        return self._rng.choice(_LOCAL_FACTS)
