"""Rollbar setup shared by HTTP and background entry points."""

import logging

import rollbar
from rollbar.logger import RollbarHandler

from app.config import get_settings


def setup_error_reporting(settings=None, logger: logging.Logger | None = None) -> bool:
    settings = settings or get_settings()
    if not settings.is_production:
        return False
    if not settings.rollbar_access_token:
        logging.getLogger(__name__).warning(
            "Rollbar reporting disabled: ROLLBAR_ACCESS_TOKEN is missing"
        )
        return False

    # Initialize in each worker child as well as the parent; SDK background
    # threads must not be inherited as the child's reporting mechanism.
    rollbar.init(settings.rollbar_access_token, environment=settings.environment)
    target = logger if logger is not None else logging.getLogger()
    if not any(isinstance(handler, RollbarHandler) for handler in target.handlers):
        handler = RollbarHandler()
        handler.setLevel(logging.ERROR)
        target.addHandler(handler)
    return True
