"""Local-only 3.2 adapter. Two distinct owner-only state roots; one-way revocation."""
import argparse
import hashlib
import json
from pathlib import Path
import threading
import sys
from source_floor import Binding, Floor, FloorError, now_ms
import evidence_office as office


class LocalDesk(office.ReadOnlyWorkbench):
    """The browser cannot supply a profile or an authority, or install signed records."""
    def __init__(self, manifest, profile, *, root, witness, service, operator_pin, provision=False):
        super().__init__(manifest, profile, cold=True)
        operator = self.operator.public_bytes_raw()
        if not hashlib.sha256(operator).hexdigest() == operator_pin:
            raise FloorError("AUTHORITY_NOT_PINNED")
        binding = Binding(
            service, operator,
            {source: (opaque, self.registry.sources[source].state_pin)
             for opaque, source in self.source_ids.items()},
        )
        self.floor = Floor(root, witness, binding)
        if provision:
            self.floor.provision(manifest["active"])
        self._sync()

    def _sync(self):
        try:
            # Even expired signatures remain checked for historical monotonicity.
            heads = self.floor.snapshot()
            latest = {k: office.SourceState.model_validate(p["registry"]["data"])
                      for k, p in heads.items()}
            now = now_ms()
            live = {p["hint"]["data"]["source_id"]: p["hint"]
                    for p in heads.values()
                    if p["hint"]["data"]["issued_ms"] <= now + 2000
                    and now < p["hint"]["data"]["expires_ms"]}
        except (ValueError, FloorError, KeyError, TypeError):
            self.registry.latest = {}
            self.ui_hints = {}
            return False
        self.registry.latest = latest
        self.ui_hints = live
        return True

    def private_update(self, pair):
        with self.lock:
            try:
                accepted = self.floor.install(pair)
            except FloorError:
                self.registry.latest = {}
                self.ui_hints = {}
                return False
            return self._sync() and accepted

    def _valid(self, ref):
        # Called before SDK look-up and again before projection, including concurrent revocation.
        return self._sync() and super()._valid(ref)

    def status(self):
        with self.lock:
            self._sync()
            return super().status()

    def listing(self):
        with self.lock:
            if not self._sync():
                return {"status": "HOLD", "sources": []}
            result = super().listing()
            # A concurrent writer can advance authorization between rows. Suppress a stale list.
            if not self._sync():
                return {"status": "HOLD", "sources": []}
            result["sources"] = [
                row for row in result["sources"]
                if self.ui_hints.get(row["source_id"], {}).get("data", {}).get("status") == "ACTIVE"]
            result["status"] = "AVAILABLE" if result["sources"] else "HOLD"
            return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workbench-exact", type=Path, required=True)
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--witness", type=Path, required=True)
    p.add_argument("--service", required=True)
    p.add_argument("--operator-pin", required=True, help="preapproved SHA256 of raw Ed25519 public key")
    p.add_argument("--profile", choices=("dual", "a-only"), default="dual")
    p.add_argument("--provision", action="store_true", help="explicit first startup only")
    p.add_argument("--ui", type=Path, default=Path(office.__file__).parent)
    a = p.parse_args()
    if not __debug__:
        raise SystemExit("HOLD: frozen input checks require normal Python mode")
    office.validate_code(a.workbench_exact, a.baseline)
    try:
        manifest = office.read_fixture()
        desk = LocalDesk(manifest, a.profile, root=a.root, witness=a.witness, service=a.service,
                         operator_pin=a.operator_pin, provision=a.provision)
    except (ValueError, KeyError, TypeError, FloorError, office.f.Closed):
        raise SystemExit("HOLD: enrollment or operator binding invalid") from None

    def ingest():
        while True:
            raw = sys.stdin.buffer.readline(16*1024 + 1)
            if not raw or len(raw) > 16*1024:
                return
            try:
                pair = json.loads(raw, object_pairs_hook=office.unique_obj)
                ok = desk.private_update(pair)
            except (ValueError, RecursionError, TypeError):
                ok = False
            print("APPLIED" if ok else "HOLD", flush=True)

    page, js = ((a.ui / f).read_bytes() for f in ("evidence.html", "app.js"))
    http, url = office.make_server(desk, page, js)
    print("Open local browser:\n" + url, flush=True)
    threading.Thread(target=ingest, daemon=True).start()
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        http.server_close()


if __name__ == "__main__":
    main()

