"""Entry point for uvicorn: `uvicorn thrift_ai.proxy.main:app`."""

from thrift_ai.proxy.app import create_app

app = create_app()
