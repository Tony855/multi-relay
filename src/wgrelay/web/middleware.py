"""中间件：request_id、错误处理、日志。"""

from __future__ import annotations

import time
import uuid

from flask import Flask, g, request

from wgrelay.errors import DomainError


def register_middleware(app: Flask) -> None:

    @app.before_request
    def _before():
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        g.start_time = time.monotonic()

    @app.after_request
    def _after(response):
        rid = getattr(g, "request_id", "")
        response.headers["X-Request-ID"] = rid

        # 访问日志（跳过静态资源/健康检查的噪音）
        path = request.path
        if not path.startswith("/static/") and path != "/api/system/health":
            try:
                elapsed_ms = round(
                    (time.monotonic() - g.start_time) * 1000, 1
                )
                logger = app.config["CONTAINER"].logger
                logger.info(
                    "http.access",
                    method=request.method,
                    path=path,
                    status=response.status_code,
                    elapsed_ms=elapsed_ms,
                    request_id=rid,
                    remote=request.remote_addr,
                )
            except Exception:
                pass

        return response

    @app.errorhandler(DomainError)
    def _domain_error(e: DomainError):
        return {"status": "error", "message": e.message}, 400

    @app.errorhandler(404)
    def _not_found(e):
        return {"status": "error", "message": "not found"}, 404

    @app.errorhandler(500)
    def _server_error(e):
        import traceback
        tb = traceback.format_exc()
        logger = app.config["CONTAINER"].logger
        logger.error("http.500",
                     request_id=getattr(g, "request_id", ""),
                     path=request.path,
                     error=str(e),
                     traceback=tb)
        try:
            app.logger.error("HTTP 500 on %s\n%s", request.path, tb)
        except Exception:
            pass
        return {"status": "error", "message": "internal server error"}, 500

    @app.errorhandler(ValueError)
    @app.errorhandler(TypeError)
    def _bad_input(e):
        return {"status": "error",
                "message": f"请求参数错误: {e}"}, 400
