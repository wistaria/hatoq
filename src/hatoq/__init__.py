"""Schedule Gmail drafts through an Apps Script deployment."""

__version__ = "0.1.0"

from .client import Scheduler
from .errors import (
    AuthenticationError,
    BackendError,
    BusyError,
    ConflictError,
    HatoqError,
    NotFoundError,
    ValidationError,
    VersionMismatchError,
)
from .models import BatchItem, BatchResult, Draft, Job, Label

__all__ = [
    "AuthenticationError",
    "BackendError",
    "BatchItem",
    "BatchResult",
    "BusyError",
    "ConflictError",
    "Draft",
    "HatoqError",
    "Job",
    "Label",
    "NotFoundError",
    "Scheduler",
    "ValidationError",
    "VersionMismatchError",
]
