"""Asks the model, which runs in its own process."""

from datetime import date
from typing import Protocol

import httpx


class ReaderDown(RuntimeError):
    """The model is off, too slow or broken."""


class Reader(Protocol):
    def read(self, message: str, today: date, *, timeout: float, again: bool = False) -> str:
        """Return what the model wrote. It is not checked yet.

        `again` asks for a different answer, because the first one could not be used.
        """


class NoReader:
    """Used when no model is installed: every message goes to a person."""

    def read(self, message: str, today: date, *, timeout: float, again: bool = False) -> str:
        raise ReaderDown("No model is installed")


class HttpReader:
    def __init__(self, http: httpx.Client):
        self._http = http

    def read(self, message: str, today: date, *, timeout: float, again: bool = False) -> str:
        body = {"message": message, "today": today.isoformat(), "again": again}
        try:
            reply = self._http.post("/read", json=body, timeout=timeout)
            reply.raise_for_status()
            return str(reply.json()["text"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            raise ReaderDown(type(error).__name__) from error
