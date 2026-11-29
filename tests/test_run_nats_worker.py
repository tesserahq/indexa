from types import SimpleNamespace
from unittest.mock import Mock
import logging
import socket

import pytest
import rollbar
from faststream import FastStream
from faststream.nats import TestNatsBroker
from nats.js.api import DeliverPolicy

import run_nats_worker
from app.core import error_reporting


def test_new_durable_starts_after_existing_stream_tail():
    assert run_nats_worker.NATS_DELIVER_POLICY is DeliverPolicy.NEW


@pytest.mark.asyncio
async def test_disabled_worker_does_not_log_nats_credentials(monkeypatch):
    settings = SimpleNamespace(
        nats_url="nats://linden_app:secret-password@nats1:4222",
        nats_enabled=False,
        nats_subjects="com.>",
        nats_queue="indexa_worker_all",
        nats_stream_name="EVT_LINDEN",
    )
    test_logger = Mock()
    monkeypatch.setattr(run_nats_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(run_nats_worker, "logger", test_logger)

    with pytest.raises(SystemExit):
        await run_nats_worker._run_async()

    logged_messages = " ".join(
        str(call.args[0])
        for method in (test_logger.debug, test_logger.info, test_logger.error)
        for call in method.call_args_list
    )
    assert settings.nats_url not in logged_messages
    assert "secret-password" not in logged_messages
    assert "NATS connection endpoint configured" in logged_messages


def test_nats_startup_failure_is_reported_before_exit(monkeypatch):
    settings = SimpleNamespace(
        is_production=True,
        environment="production",
        rollbar_access_token="test-token",
    )
    monkeypatch.setattr(error_reporting, "get_settings", lambda: settings)
    initialize = Mock()
    report = Mock()
    wait = Mock()
    monkeypatch.setattr(rollbar, "init", initialize)
    monkeypatch.setattr(rollbar, "report_exc_info", report)
    monkeypatch.setattr(rollbar, "wait", wait)

    async def fail():
        raise socket.gaierror(-3, "Temporary failure in name resolution")

    monkeypatch.setattr(run_nats_worker, "_run_async", fail)
    root = logging.getLogger()
    handlers = root.handlers[:]
    try:
        with pytest.raises(socket.gaierror):
            run_nats_worker.main()
    finally:
        root.handlers[:] = handlers

    initialize.assert_called_once_with("test-token", environment="production")
    report.assert_called_once()
    assert report.call_args.args[0][0] is socket.gaierror
    wait.assert_called_once()


@pytest.mark.asyncio
async def test_nats_dispatch_failure_is_reported(monkeypatch):
    settings = SimpleNamespace(
        is_production=True,
        environment="production",
        rollbar_access_token="test-token",
        nats_url="nats://localhost:4222",
        nats_enabled=True,
        nats_subjects="com.>",
        nats_queue="indexa_worker_all",
        nats_stream_name="EVT_LINDEN",
    )
    monkeypatch.setattr(run_nats_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(rollbar, "init", Mock())
    report = Mock()
    monkeypatch.setattr(rollbar, "report_exc_info", report)
    monkeypatch.setattr(
        run_nats_worker.process_nats_event_task,
        "delay",
        Mock(side_effect=ConnectionError("Redis unavailable")),
    )

    def create_test_app(broker, **kwargs):
        app = FastStream(broker, **kwargs)

        async def run():
            async with TestNatsBroker(broker):
                # FastStream 0.7.8 replaces the broker logger with a mock in
                # test mode. Restore the configured logger so this test
                # exercises the real error reporting path.
                monkeypatch.setattr(
                    broker.config.logger.logger, "logger", run_nats_worker.logger
                )
                with pytest.raises(ConnectionError, match="Redis unavailable"):
                    await broker.publish({}, subject="com.test")

        monkeypatch.setattr(app, "run", run)
        return app

    monkeypatch.setattr(run_nats_worker, "FastStream", create_test_app)
    root = logging.getLogger()
    handlers = root.handlers[:]
    try:
        error_reporting.setup_error_reporting(settings)
        await run_nats_worker._run_async()
    finally:
        root.handlers[:] = handlers

    report.assert_called_once()
    assert report.call_args.args[0][0] is ConnectionError
