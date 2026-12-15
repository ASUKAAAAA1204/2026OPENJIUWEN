"""Install a session boundary around the single-launch P1 HTTP server."""
from threading import Condition


def with_logout(factory, desk, html, js):
    server, url = factory(desk, html, js)
    base = server.RequestHandlerClass
    gate = Condition()
    closed = False
    active = 0

    class Session(base):
        def _response(self, status, *args, **kwargs):
            # Commit output before the logout barrier, or discard it entirely.
            with gate:
                if closed:
                    return super()._response(404)
                return super()._response(status, *args, **kwargs)

        def _serve(self, handler):
            nonlocal active
            with gate:
                if closed:
                    return super()._response(404)
                active += 1
            try:
                handler()
            finally:
                with gate:
                    active -= 1
                    gate.notify_all()

        def do_GET(self):
            self._serve(super().do_GET)

        def do_POST(self):
            nonlocal closed
            if self.path != "/api/logout":
                return self._serve(super().do_POST)
            if not (self.origin_ok(post=True) and self.authorized()
                    and self.headers.get_all("Content-Length", []) == ["2"]
                    and self.headers.get_all("Content-Type", []) == ["application/json"]
                    and not self.headers.get_all("Transfer-Encoding")
                    and self.rfile.read(2) == b"{}"):
                return super()._response(404)
            with gate:
                closed = True
                gate.notify_all()
                if not gate.wait_for(lambda: active == 0, timeout=8):
                    return super()._response(503)
            super()._response(204, extra=(("Set-Cookie",
                "read_evidence=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"),))

    server.RequestHandlerClass = Session
    return server, url
