"""Errors in the same JSON shape Anthropic uses, so existing SDKs handle them normally."""

from fastapi.responses import JSONResponse


def anthropic_error(status_code: int, error_type: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"type": "error", "error": {"type": error_type, "message": message}},
    )
