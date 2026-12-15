"""3.2 / POSIX-only local signed state floor; contains no key generation or business cells.

SQLite super-journal synchronizes events, heads and an independently retained witness.
The owner must protect both directories (and their parents). Not resistant to common
rollback of both directories. The side index is not an external trusted clock.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Mapping
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import json
import os
import re
import sqlite3
import stat
import time

PROTO = "temis.d379.finance-evidence.v2"
STATE = "two-source-preflight-admission-state-v1"
VIEW = "two-source-ui-state-hint-v2"
SIZE = 2**20


class FloorError(Exception):
    """Store is not proven current. No private/internal diagnostic crosses HTTP."""


class InvalidInput(ValueError):
    pass


def require(ok):
    if not ok:
        raise FloorError("UNTRUSTED_FLOOR")


def valid(ok):
    if not ok:
        raise InvalidInput("UNVERIFIED_INPUT")


def wire(x):
    # Constrained to printable ASCII, fixed keys and JSON safe unsigned integers.
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(x):
    return sha256(wire(x)).hexdigest()


def now_ms():
    return time.time_ns() // 1_000_000


def token(x):
    return type(x) is str and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", x) is not None


def is_hex(x, n):
    return type(x) is str and len(x) == n and re.fullmatch("[0-9a-f]+", x) is not None


@dataclass(frozen=True)
class Binding:
    service: str
    operator: bytes
    scopes: Mapping[str, tuple[str, str]]

    def __post_init__(self):
        valid(token(self.service) and type(self.operator) is bytes and len(self.operator) == 32)
        valid(type(self.scopes) is dict and 1 <= len(self.scopes) <= 64)
        for source, pair in self.scopes.items():
            valid(token(source) and type(pair) is tuple and len(pair) == 2)
            valid(is_hex(pair[0], 32) and is_hex(pair[1], 64))
        valid(len(set(v[0] for v in self.scopes.values())) == len(self.scopes))
        object.__setattr__(self, "scopes", MappingProxyType(dict(self.scopes)))

    @property
    def identity(self):
        return digest(["source-floor-3.2", self.service, sha256(self.operator).hexdigest(),
                       dict(self.scopes)])


def _body(envelope, key, domain, keys):
    valid(type(envelope) is dict and set(envelope) == {"data", "signature"})
    data, signature = envelope["data"], envelope["signature"]
    valid(is_hex(signature, 128) and type(data) is dict and set(data) == keys)
    try:
        key.verify(bytes.fromhex(signature), wire([PROTO, domain, data]))
    except InvalidSignature:
        raise InvalidInput("UNVERIFIED_INPUT") from None
    return data


def verify(pair, binding, *, fresh):
    valid(type(pair) is dict and set(pair) == {"registry", "hint"})
    key = Ed25519PublicKey.from_public_bytes(binding.operator)
    rec = _body(pair["registry"], key, STATE,
                {"source", "sequence", "registry_scope_sha256", "status"})
    hint = _body(pair["hint"], key, VIEW,
                 {"tag", "source_id", "version", "status", "issued_ms", "expires_ms"})
    name, seq = rec["source"], rec["sequence"]
    valid(token(name) and name in binding.scopes)
    valid(type(seq) is int and type(hint["version"]) is int and hint["version"] == seq)
    valid((seq, rec["status"]) in [(1, "ACTIVE"), (2, "REVOKED")])
    valid(hint["tag"] == "LOCAL_UI_STATE_V2" and rec["status"] == hint["status"])
    valid((hint["source_id"], rec["registry_scope_sha256"]) == binding.scopes[name])
    start, end = hint["issued_ms"], hint["expires_ms"]
    valid(type(start) is int and type(end) is int and 0 <= start < end < 2**53)
    valid(end - start <= 120_000)
    if fresh:
        now = now_ms()
        valid(start <= now + 2000 and now < end)
    valid(len(wire(pair)) <= 2048)
    return name, seq


SCHEMA = {
    "events": "CREATE TABLE events (source TEXT NOT NULL, seq INTEGER NOT NULL, pair BLOB NOT NULL, PRIMARY KEY(source,seq)) STRICT",
    "heads": "CREATE TABLE heads (source TEXT PRIMARY KEY, seq INTEGER NOT NULL, pair_sha TEXT NOT NULL) STRICT",
    "witness": "CREATE TABLE witness (id INTEGER PRIMARY KEY, binding TEXT NOT NULL, head_sha TEXT NOT NULL) STRICT",
}


def safe_path(p, directory):
    st = p.lstat()
    require(p.resolve(strict=True) == p and st.st_uid == os.geteuid())
    if directory:
        require(stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o700)
    else:
        require(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600)
        require(st.st_nlink == 1 and st.st_size <= SIZE)
    return st.st_dev, st.st_ino


def db_uri(p):
    return p.as_uri() + "?mode=rw"


class Floor:
    def __init__(self, root: Path, witness: Path, binding: Binding):
        self.paths = tuple(Path(x).absolute() / "floor.sqlite" for x in (root, witness))
        self.binding = binding
        require(self.paths[0] != self.paths[1])
        require(not any(a.parent in b.parents for a, b in (self.paths, self.paths[::-1])))

    def _paths(self, create):
        ids = []
        for path in self.paths:
            ids.append(safe_path(path.parent, True))
        require(ids[0] != ids[1] and ids[0][0] == ids[1][0])
        for path in self.paths:
            if create:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                os.close(fd)
            ids.append(safe_path(path, False))
            require(not any(os.path.lexists(f"{path}-{name}") for name in ("wal", "shm")))
            j = Path(f"{path}-journal")
            if os.path.lexists(j):
                safe_path(j, False)
        return ids

    @contextmanager
    def _db(self, *, create=False, writing=False):
        conn = None
        try:
            ids = self._paths(create)
            conn = sqlite3.connect(db_uri(self.paths[0]), timeout=1.5, uri=True,
                                   isolation_level=None, cached_statements=0)
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("ATTACH DATABASE ? AS guard", (db_uri(self.paths[1]),))
            for db in ("main", "guard"):
                require(conn.execute(f"PRAGMA {db}.journal_mode").fetchone() == ("delete",))
                conn.execute(f"PRAGMA {db}.synchronous=FULL")
                require(conn.execute(f"PRAGMA {db}.synchronous").fetchone() == (2,))
            if writing:
                conn.execute("BEGIN IMMEDIATE")
            else:
                conn.execute("PRAGMA query_only=ON")
                conn.execute("BEGIN")
            if create:
                conn.execute(SCHEMA["events"])
                conn.execute(SCHEMA["heads"])
                conn.execute(SCHEMA["witness"].replace("TABLE witness", "TABLE guard.witness"))
            for db, expected in (("main", ("events", "heads")), ("guard", ("witness",))):
                schema = list(conn.execute(
                    f"SELECT name, sql FROM {db}.sqlite_schema WHERE sql IS NOT NULL ORDER BY name"))
                require(schema == [(k, SCHEMA[k]) for k in expected])
                require(conn.execute(f"PRAGMA {db}.quick_check").fetchall() == [("ok",)])
            yield conn
            require(ids == self._paths(False))
            conn.commit()
            require(ids == self._paths(False))
        except (ValueError, TypeError, KeyError, OverflowError, OSError, sqlite3.Error,
                RecursionError, AttributeError):
            raise FloorError("UNTRUSTED_FLOOR") from None
        finally:
            if conn is not None:
                conn.close()

    def _read(self, cx):
        current = {}
        for name, seq, raw in cx.execute("SELECT source,seq,pair FROM events ORDER BY source,seq"):
            require(type(raw) is bytes and len(raw) <= 2048)
            pair = json.loads(raw)
            require(raw == wire(pair))
            require((name, seq) == verify(pair, self.binding, fresh=False))
            require(seq == (1 if name not in current else 2))
            current[name] = pair
        require(current.keys() == self.binding.scopes.keys())
        heads = [(name, p["registry"]["data"]["sequence"], digest(p))
                 for name, p in sorted(current.items())]
        require(cx.execute("SELECT source,seq,pair_sha FROM heads ORDER BY source").fetchall() == heads)
        require(cx.execute("SELECT id,binding,head_sha FROM guard.witness").fetchall() ==
                [(1, self.binding.identity, digest(heads))])
        return current

    def _store(self, cx, pair, name, seq):
        cx.execute("INSERT INTO events VALUES (?,?,?)", (name, seq, wire(pair)))
        cx.execute("INSERT OR REPLACE INTO heads VALUES (?,?,?)", (name, seq, digest(pair)))
        heads = cx.execute("SELECT source,seq,pair_sha FROM heads ORDER BY source").fetchall()
        cx.execute("INSERT OR REPLACE INTO guard.witness VALUES (1,?,?)",
                   (self.binding.identity, digest(heads)))

    def provision(self, pairs):
        if type(pairs) is not list or len(pairs) != len(self.binding.scopes):
            raise FloorError("PROVISION_INVALID")
        with self._db(create=True, writing=True) as cx:
            for pair in pairs:
                name, seq = verify(pair, self.binding, fresh=True)
                require(seq == 1)
                self._store(cx, pair, name, seq)
            self._read(cx)

    def snapshot(self):
        # Return signed heads, including expired tombstones. Consumer filters expired hints.
        with self._db() as cx:
            result = self._read(cx)
        return result

    def install(self, pair):
        try:
            name, seq = verify(pair, self.binding, fresh=True)
        except (InvalidInput, KeyError, TypeError, ValueError, RecursionError):
            return False
        with self._db(writing=True) as cx:
            prior = self._read(cx)[name]
            previous = prior["registry"]["data"]["sequence"]
            if seq == previous:
                return wire(pair) == wire(prior)
            if seq != previous + 1 or seq != 2:
                return False
            self._store(cx, pair, name, seq)
            self._read(cx)
        return True

