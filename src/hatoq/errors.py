"""Errors exposed by the library and their corresponding CLI exit codes."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import BatchResult


class HatoqError(Exception):
    exit_code = 1
    partial_result: BatchResult | None = None

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


class ValidationError(HatoqError):
    exit_code = 2


class AuthenticationError(HatoqError):
    exit_code = 3


class NotFoundError(HatoqError):
    exit_code = 4


class ConflictError(HatoqError):
    exit_code = 4


class BusyError(HatoqError):
    exit_code = 5


class BackendError(HatoqError):
    pass


class VersionMismatchError(BackendError):
    pass
