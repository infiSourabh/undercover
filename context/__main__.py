"""Serve the context layer on the laptop."""

import uvicorn

from context.server import build_server

if __name__ == "__main__":
    app = build_server().streamable_http_app()
    uvicorn.run(app, host="127.0.0.1", port=8006)
