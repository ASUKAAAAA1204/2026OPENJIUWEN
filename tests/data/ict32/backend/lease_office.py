"""P1 trusted-local read office. Verify-only service. No HTTP enrollment or renewal."""
import argparse
import json
from pathlib import Path
import secrets
import sys
import threading
from source_floor import Binding, FloorError, digest, valid
from lease_boot import context, verify_ticket, ui_sha
from lease_floor import LeasedFloor, ClockGuard
import evidence_office as office
from durable_office import LocalDesk

AUD = b"__LOCAL_AUDIENCE_SHA256__"
PUB = b"__OPERATOR_VERIFY_ONLY_PUBKEY__"


class LeaseDesk(LocalDesk):
    def __init__(self, config, sources, viewer, root, witness, clock, enrollment):
        cfg = config["context"]
        profile = config["roster"][viewer]
        # Frozen code validates public coordinates and signed mapper inputs; it is
        # deliberately initialized cold, never loading the old UI hint generation.
        cold = {"shape":"PUBLIC_FIXTURE_TRUST_KEYS_ONLY_V2", "operator":cfg["operator"],
                "sources":sources, "active":[], "demo_revoke_b":None}
        office.ReadOnlyWorkbench.__init__(self, cold, profile, cold=True)
        binding = Binding(cfg["service"], self.operator.public_bytes_raw(),
                          {name:(opaque, self.registry.sources[name].state_pin)
                           for opaque, name in self.source_ids.items()})
        self.clock = clock
        self.floor = LeasedFloor(root, witness, binding, profile, viewer,
            {self.source_ids[k] for k in self.ui_scope}, context_sha=digest(cfg),
            roster=config["roster"], clock=clock)
        if enrollment is not None:
            self.floor.provision(enrollment)
        self._sync()

    def _sync(self):
        try:
            heads = self.floor.snapshot()
            now = self.clock.check()
            live = {p["hint"]["data"]["source_id"]:p["hint"] for p in heads.values()
                    if p["hint"]["data"]["issued_ms"] <= now < p["hint"]["data"]["expires_ms"]}
            latest = {k: office.SourceState.model_validate(p["registry"]["data"])
                      for k,p in heads.items()}
        except (ValueError, FloorError, KeyError, TypeError):
            self.registry.latest = {}
            self.ui_hints = {}
            return False
        self.registry.latest = latest
        self.ui_hints = live
        return True

    def inspect(self, source_id, row_id):
        with self.lock:
            if not self._sync() or source_id not in self.ui_hints:
                return {"status":"HOLD"}
            before = self.ui_hints[source_id]
        result = super().inspect(source_id, row_id)
        with self.lock:
            if not self._sync() or self.ui_hints.get(source_id) != before:
                return {"status":"HOLD"}
            return result


def launch(a, packet, challenge, html, js):
    valid(type(packet) is dict and set(packet)=={"ticket","config","sources","enrollment"})
    config, sources, enrollment = packet["config"], packet["sources"], packet["enrollment"]
    ctx = config["context"]
    valid(a.provision == (enrollment is not None))
    valid(html.count(PUB)==1 and html.count(AUD)==1)
    valid(ctx == context(a.service, a.installation, a.root, a.witness, ctx["supervisor"],
                         ctx["operator"], sources, ui_sha(html,js)))
    clock = ClockGuard()
    verify_ticket(packet["ticket"], challenge, config, a.config_pin, a.viewer, a.profile,
                  enrollment, a.operator_pin, a.supervisor_pin, clock)
    desk = LeaseDesk(config, sources, a.viewer, a.root, a.witness, clock, enrollment)
    html = html.replace(AUD, desk.floor.recipient.encode("ascii"))
    return office.make_server(desk, html, js), desk


def main():
    if not __debug__:
        raise SystemExit("HOLD: ordinary Python mode required")
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("workbench-exact","baseline","root","witness","ui"):
        p.add_argument("--"+arg,type=Path,required=True)
    for arg in ("service","installation","operator-pin","supervisor-pin","config-pin","viewer"):
        p.add_argument("--"+arg,required=True)
    p.add_argument("--profile", choices=("dual", "a-only"), required=True)
    p.add_argument("--provision",action="store_true")
    a = p.parse_args()
    try:
        office.validate_code(a.workbench_exact, a.baseline)
        html, js = ((a.ui / name).read_bytes() for name in ("evidence.html","app.js"))
        challenge = secrets.token_hex(32)
        print("CHALLENGE", challenge, flush=True)
        (http, url), desk = launch(a, office.read_fixture(), challenge, html, js)
    except (AssertionError, ValueError, KeyError, TypeError, AttributeError, OSError,
            FloorError, RecursionError, OverflowError, office.f.Closed):
        raise SystemExit("HOLD: private registration, state or ticket invalid") from None

    def ingest():
        while True:
            raw = sys.stdin.buffer.readline(16*1024 + 1)
            if not raw or len(raw) > 16*1024:
                return
            try:
                pair = json.loads(raw, object_pairs_hook=office.unique_obj)
                ok = desk.private_update(pair)
            except (ValueError, RecursionError, TypeError, OverflowError):
                ok = False
            print("APPLIED" if ok else "HOLD", flush=True)

    print(url,flush=True)
    threading.Thread(target=ingest,daemon=True).start()
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        http.server_close()


if __name__ == "__main__":
    main()
