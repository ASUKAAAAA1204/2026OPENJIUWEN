"""3.2/P1: local signed epochs with durable, audience-bound short read leases.

The broker and this module are verify-only. P0 is a separate, frozen format.
Neither the clock nor both stores together are rollback-resistant.
"""
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from source_floor import (Floor, STATE, _body, require, valid, digest,
                          token, is_hex, now_ms, wire)
import json
import os
import time

LEASE = "two-source-ui-lease-v3"
TAG = "LOCAL_UI_LEASE_V3"
MAX_AUDIENCES = 2
HINT_KEYS = {"tag", "source_id", "version", "status", "lease_sequence", "issued_ms",
             "expires_ms", "audience_sha256", "epoch_sha256"}
REG_KEYS = {"source", "sequence", "registry_scope_sha256", "status"}


def audience(context_sha, profile, viewer):
    valid(profile in ("dual", "a-only") and is_hex(viewer, 32) and is_hex(context_sha, 64))
    return digest(["v3-audience", context_sha, profile, viewer])


class ClockGuard:
    """Trusted host time is a prerequisite; stop on drift, no recovery in this session."""
    def __init__(self, wall=now_ms, mono=time.monotonic_ns):
        self.wall, self.mono = wall, mono
        self.start, self.base = wall(), mono()
        self.last = self.start
        self.failed = False

    def check(self, floor=0):
        now = self.wall()
        elapsed = (self.mono() - self.base) // 1_000_000
        if (elapsed < 0 or elapsed >= 600_000 or now < self.last or now < floor
                or abs(now - self.start - elapsed) > 2000):
            self.failed = True
        require(not self.failed)
        self.last = now
        return now


def verified(pair, binding, *, recipient=None, fresh_at=None):
    valid(type(pair) is dict and set(pair) == {"registry", "hint"})
    key = Ed25519PublicKey.from_public_bytes(binding.operator)
    state = _body(pair["registry"], key, STATE, REG_KEYS)
    hint = _body(pair["hint"], key, LEASE, HINT_KEYS)
    name, epoch, status = state["source"], state["sequence"], state["status"]
    valid(token(name) and name in binding.scopes)
    valid(type(epoch) is int and (epoch, status) in [(1, "ACTIVE"), (2, "REVOKED")])
    valid((hint["source_id"], state["registry_scope_sha256"]) == binding.scopes[name])
    valid(type(hint["version"]) is int and hint["version"] == epoch)
    valid(hint["tag"] == TAG and hint["status"] == status)
    valid(hint["epoch_sha256"] == digest(pair["registry"]))
    valid(is_hex(hint["audience_sha256"], 64))
    if recipient is not None:
        valid(recipient == hint["audience_sha256"])
    number = hint["lease_sequence"]
    valid(type(number) is int and 1 <= number < 2**53)
    valid(epoch == 1 or number == 1)
    start, end = hint["issued_ms"], hint["expires_ms"]
    valid(type(start) is int and type(end) is int and 0 <= start < end < 2**53)
    valid(1 <= end-start <= 120_000 and len(wire(pair)) <= 2048)
    if fresh_at is not None:
        # A late authenticated withdrawal must still shut down the read.
        # Its expired status hint will never be displayed.
        valid(start <= fresh_at and (epoch == 2 or fresh_at < end))
    return name, epoch, hint


class LeasedFloor(Floor):
    """One authorization journal shared by local readers, one highest lease per audience.

    Each record stores immutable registry epoch and the current lease tips. The separate
    witness commits all registry/lease tips, including the pre-revocation epoch. A
    superseded lease is not an immutable historical log; only its successor is retained.
    """
    def __init__(self, root, witness, binding, profile, viewer, allowed, *, context_sha, roster, clock):
        super().__init__(root, witness, binding)
        self.old_paths = self.paths
        self.paths = tuple(p.with_name("floor-v3.sqlite") for p in self.paths)
        self.allowed = frozenset(allowed)
        valid(0 < len(self.allowed) <= len(binding.scopes) == 2)
        valid(self.allowed.issubset(binding.scopes))
        valid((profile == "dual") == (len(self.allowed) == 2))
        valid(type(roster) is dict and len(roster) == 2 and roster.get(viewer) == profile)
        self.permitted = {audience(context_sha, role, name):role for name,role in roster.items()}
        self.recipient = audience(context_sha, profile, viewer)
        self.anchor = digest(["local-lease-3.2", context_sha, binding.identity, roster])
        self.clock = clock

    def _paths(self, create):
        # P0 cannot silently become a fresh authority. Require an independent store.
        require(not any(os.path.lexists(p) for p in self.old_paths))
        return super()._paths(create)

    def _read_all(self, cx):
        current, commits, high_time = {}, [], 0
        for name, epoch, raw in cx.execute("SELECT source,seq,pair FROM events ORDER BY source,seq"):
            require(type(raw) is bytes and 0 < len(raw) <= 16_384)
            rec = json.loads(raw)
            require(type(rec) is dict and set(rec) == {"registry", "leases"} and wire(rec) == raw)
            leases = rec["leases"]
            require(type(leases) is dict and 1 <= len(leases) <= MAX_AUDIENCES)
            require(epoch == (2 if name in current else 1))
            for recipient, hint in leases.items():
                packet = {"registry": rec["registry"], "hint": hint}
                require(recipient in self.permitted)
                require(self.permitted[recipient] == "dual" or name == "LOCAL_600519_STRUCTURED_MAPPING")
                require(verified(packet, self.binding, recipient=recipient)[:2] == (name, epoch))
                high_time = max(high_time, hint["data"]["issued_ms"])
            current[name] = rec
            commits.append((name, epoch, digest(rec)))
        require(current.keys() == self.binding.scopes.keys())
        latest = [(name, rec["registry"]["data"]["sequence"], digest(rec))
                  for name, rec in sorted(current.items())]
        require(cx.execute("SELECT source,seq,pair_sha FROM heads ORDER BY source").fetchall() == latest)
        expected = [(1, self.anchor, digest(commits))]
        require(cx.execute("SELECT id,binding,head_sha FROM guard.witness").fetchall() == expected)
        self.clock.check(high_time)
        return current

    def _persist(self, cx, name, epoch, rec):
        cx.execute("INSERT OR REPLACE INTO events VALUES (?,?,?)", (name, epoch, wire(rec)))
        cx.execute("INSERT OR REPLACE INTO heads VALUES (?,?,?)", (name, epoch, digest(rec)))
        commits = [(n, seq, digest(json.loads(raw))) for n, seq, raw in
                   cx.execute("SELECT source,seq,pair FROM events ORDER BY source,seq")]
        cx.execute("INSERT OR REPLACE INTO guard.witness VALUES (1,?,?)",
                   (self.anchor, digest(commits)))

    def _single(self, pair):
        return {"registry": pair["registry"], "leases": {self.recipient: pair["hint"]}}

    def provision(self, pairs):
        require(type(pairs) is list and len(pairs) in (2, 3, 4))
        require(self.allowed == self.binding.scopes.keys())
        with self._db(create=True, writing=True) as cx:
            seen = set()
            for pair in pairs:
                name, epoch, h = verified(pair, self.binding, recipient=self.recipient, fresh_at=self.clock.check())
                require((name, epoch) not in seen and h["lease_sequence"] == 1)
                require(epoch == 1 or (name, 1) in seen)
                self._persist(cx, name, epoch, self._single(pair))
                seen.add((name, epoch))
            self._read_all(cx)

    def snapshot(self):
        with self._db() as cx:
            latest = self._read_all(cx)
            return {name: {"registry": rec["registry"], "hint": rec["leases"][self.recipient]}
                    for name, rec in latest.items()
                    if name in self.allowed and self.recipient in rec["leases"]}

    def install(self, pair):
        try:
            name, epoch, h = verified(pair, self.binding, recipient=self.recipient, fresh_at=self.clock.check())
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return False
        if name not in self.allowed:
            return False
        with self._db(writing=True) as cx:
            prior = self._read_all(cx)[name]
            old_version = prior["registry"]["data"]["sequence"]
            now = self.clock.check()
            if h["issued_ms"] > now or (h["status"] == "ACTIVE" and h["expires_ms"] <= now):
                return False
            if old_version == epoch:
                if wire(prior["registry"]) != wire(pair["registry"]):
                    return False
                previous = prior["leases"].get(self.recipient)
                if previous is not None and wire(previous) == wire(pair["hint"]):
                    return True
                if epoch != 1:  # withdrawals are final, not renewable
                    return False
                if previous is None:
                    if len(prior["leases"]) >= MAX_AUDIENCES or h["lease_sequence"] != 1:
                        return False
                else:
                    old = previous["data"]
                    if not (h["lease_sequence"] == old["lease_sequence"]+1
                            and h["issued_ms"] > old["issued_ms"]
                            and h["expires_ms"] > old["expires_ms"]):
                        return False
                prior["leases"][self.recipient] = pair["hint"]
                rec = prior
            elif old_version == 1 and epoch == 2:
                rec = self._single(pair)
            else:
                return False
            self._persist(cx, name, epoch, rec)
            self._read_all(cx)
        return True
