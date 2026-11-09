import os
from typing import Optional

from starlette.datastructures import Headers
from starlette.responses import FileResponse, RedirectResponse, Response
from starlette.types import Receive, Scope, Send


def _extract_host(scope: Scope) -> str:
    raw_headers = scope.get("headers")
    if raw_headers is not None:
        headers = Headers(raw=raw_headers)
        host_header = headers.get("host")
        if host_header:
            if host_header.startswith("["):
                idx = host_header.rfind("]")
                if idx != -1:
                    return host_header[:idx + 1]
                return host_header
            return host_header.split(":", 1)[0]

    server = scope.get("server")
    if server and server[0]:
        srv_host = server[0]
        if ":" in srv_host and not srv_host.startswith("["):
            return f"[{srv_host}]"
        return srv_host
    return "localhost"


class RedirectApp:
    """ASGI app for port 8080: serves /ca.crt and redirects everything else to HTTPS."""

    def __init__(self, ca_cert_path: Optional[str] = None) -> None:
        self.ca_cert_path = ca_cert_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return

        if scope["type"] != "http":
            return

        if scope.get("method") == "GET" and scope.get("path") == "/ca.crt":
            cert_path = self.ca_cert_path or os.environ.get("HASC_CA_CERT")
            if not cert_path or not os.path.isfile(cert_path):
                response = Response("Not Found", status_code=404, media_type="text/plain")
                await response(scope, receive, send)
                return

            response = FileResponse(cert_path, media_type="application/x-x509-ca-cert")
            await response(scope, receive, send)
            return

        host = _extract_host(scope)
        path = scope.get("path") or "/"
        if not path.startswith("/"):
            path = "/" + path

        query_string = scope.get("query_string", b"")
        if isinstance(query_string, bytes):
            query = query_string.decode("latin-1")
        else:
            query = str(query_string)

        if query:
            target_url = f"https://{host}{path}?{query}"
        else:
            target_url = f"https://{host}{path}"

        response = RedirectResponse(url=target_url, status_code=308)
        await response(scope, receive, send)


def create_app(ca_cert_path: Optional[str] = None) -> RedirectApp:
    return RedirectApp(ca_cert_path=ca_cert_path)


create_redirect_app = create_app
app = create_app()
redirect_app = app
