"""ASGI entrypoint: `uvicorn library.main:app`."""

import logging

from fastapi import FastAPI

from library.app import create_app
from library.mcp_rejected_log import logger as rejected_logger
from library.mcp_server import call_logger
from library.telemetry import configure_logging

# uvicorn configures only its own loggers, so without a root handler every
# `library` record below WARNING is dropped (Python's last-resort handler
# prints WARNING and up, unformatted). The root handler gives those warnings
# the worker's format, household included; the MCP call log and the MCP
# rejected-request log are the INFO streams turned on (docs/observability.md).
configure_logging(logging.WARNING)
call_logger.setLevel(logging.INFO)
rejected_logger.setLevel(logging.INFO)

app: FastAPI = create_app()
