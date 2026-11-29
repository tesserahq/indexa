import logging
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import rollbar
from celery.signals import (
    after_setup_logger,
    after_setup_task_logger,
    task_failure,
    worker_process_init,
)

from app.core import celery_app as celery_module
from app.core.error_reporting import setup_error_reporting


@pytest.fixture
def reports(monkeypatch):
    settings = SimpleNamespace(
        is_production=True,
        environment="production",
        rollbar_access_token="test-token",
        otel_enabled=False,
    )
    monkeypatch.setattr(celery_module, "settings", settings)
    monkeypatch.setattr(rollbar, "init", Mock())
    report = Mock()
    monkeypatch.setattr(rollbar, "report_exc_info", report)
    loggers = [logging.getLogger(), logging.getLogger("celery.task")]
    original = [(logger, logger.handlers[:], logger.propagate) for logger in loggers]
    yield report
    for logger, handlers, propagate in original:
        logger.handlers[:] = handlers
        logger.propagate = propagate


@pytest.mark.parametrize("signal", [after_setup_logger, after_setup_task_logger])
def test_worker_logging_reports_dns_failure_once_after_repeated_setup(signal, reports):
    logger = (
        logging.getLogger("celery.task")
        if signal is after_setup_task_logger
        else logging.getLogger()
    )
    logger.propagate = False
    signal.send(sender=None, logger=logger)
    signal.send(sender=None, logger=logger)

    try:
        raise socket.gaierror(-3, "Temporary failure in name resolution")
    except socket.gaierror:
        logger.exception("Linden indexing failed")

    reports.assert_called_once()
    assert reports.call_args.args[0][0] is socket.gaierror


def test_worker_child_initializes_rollbar_when_tracing_is_disabled(reports):
    worker_process_init.send(sender=None)

    rollbar.init.assert_called_with("test-token", environment="production")


def test_failed_celery_task_reaches_rollbar(reports):
    after_setup_logger.send(sender=None, logger=logging.getLogger())

    @celery_module.celery_app.task(name="tests.rollbar_dns_failure")
    def fail():
        raise socket.gaierror(-3, "Temporary failure in name resolution")

    result = fail.apply(throw=False)

    assert result.failed()
    assert any(call.args[0][0] is socket.gaierror for call in reports.call_args_list)
    assert any(
        call.kwargs.get("extra_data") == {"task": fail.name, "task_id": result.id}
        for call in reports.call_args_list
    )


def test_task_failure_reports_traceback_with_task_context(reports):
    task = Mock()
    task.name = "app.tasks.index_entity_task"
    try:
        raise socket.gaierror(-3, "Temporary failure in name resolution")
    except socket.gaierror as error:
        exc_info = (type(error), error, error.__traceback__)
        task_failure.send(
            sender=task,
            task_id="task-123",
            exception=error,
            einfo=SimpleNamespace(exc_info=exc_info),
        )

    reports.assert_called_once_with(
        exc_info,
        extra_data={"task": "app.tasks.index_entity_task", "task_id": "task-123"},
    )


@pytest.mark.parametrize("production,token", [(False, "test-token"), (True, None)])
def test_reporting_is_disabled_without_production_credentials(
    production, token, reports
):
    enabled = setup_error_reporting(
        SimpleNamespace(
            is_production=production,
            rollbar_access_token=token,
            environment="production" if production else "test",
        )
    )

    assert enabled is False
    rollbar.init.assert_not_called()
    reports.assert_not_called()
