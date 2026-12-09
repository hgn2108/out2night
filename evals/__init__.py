"""Offline evals. Runs are traced in Langfuse under the "eval" environment."""

import os

from dotenv import load_dotenv

load_dotenv()
os.environ.setdefault("LANGFUSE_TRACING_ENVIRONMENT", "eval")

import tracing  # noqa: E402

tracing.setup()
