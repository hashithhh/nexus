"""Run with `python -m gateway`; GATEWAY_HOST/GATEWAY_PORT override the bind address."""

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "gateway.app:app",
        host=os.environ.get("GATEWAY_HOST", "0.0.0.0"),
        port=int(os.environ.get("GATEWAY_PORT", "8080")),
        log_level="info",
    )


if __name__ == "__main__":
    main()
