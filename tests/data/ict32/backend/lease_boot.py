"""Verify-only private launch ticket. There are no grant or signing handlers."""
from hashlib import sha256
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from source_floor import _body, valid, digest, is_hex, token
from lease_floor import audience

START_DOMAIN = "two-source-supervisor-launch-v3"
START_KEYS = {"challenge","mode","config_sha256","enrollment_sha256","viewer","profile",
              "issued_ms","expires_ms"}


def pin(raw):
    return sha256(raw).hexdigest()


def ui_sha(html, js):
    return digest([pin(html), pin(js)])


def context(service, installation, root, witness, supervisor, owner, sources, ui_hash):
    valid(token(service) and is_hex(installation, 32) and is_hex(ui_hash, 64))
    roots = [str(x.resolve(strict=True)) for x in (root, witness)]
    valid(roots == [str(x.absolute()) for x in (root, witness)])
    valid(all(is_hex(raw, 64) for raw in (supervisor, owner)))
    valid(len(sources)==2 and all(is_hex(v["mapper"],64) for v in sources.values()))
    valid(len({supervisor, owner, *(v["mapper"] for v in sources.values())}) == 4)
    return {"service": service, "installation":installation, "roots_sha256":digest(roots),
            "supervisor": supervisor, "operator":owner, "sources_sha256":digest(sources),
            "ui_sha256":ui_hash}


def verify_ticket(ticket, challenge, config, expected_sha, viewer, profile, enrollment,
                  owner_pin, supervisor_pin, clock):
    valid(type(config) is dict and set(config)=={"context","roster"})
    valid(digest(config)==expected_sha and config["roster"][viewer]==profile)
    raw = config["context"]
    audience(digest(raw), profile, viewer)
    owner = bytes.fromhex(raw["operator"])
    supervisor = bytes.fromhex(raw["supervisor"])
    valid(pin(owner) == owner_pin and pin(supervisor) == supervisor_pin and owner != supervisor)
    key = Ed25519PublicKey.from_public_bytes(supervisor)
    body = _body(ticket, key, START_DOMAIN, START_KEYS)
    start, end = body["issued_ms"], body["expires_ms"]
    valid(type(start) is int and type(end) is int and 0 <= start < end < 2**53)
    valid(end-start<=30_000 and start <= clock.check() < end)
    valid(body["challenge"] == challenge and body["config_sha256"] == expected_sha)
    valid(body["viewer"]==viewer and body["profile"]==profile)
    valid(body["mode"]==("OPEN" if enrollment is None else "CREATE"))
    valid(body["enrollment_sha256"]==digest(enrollment))
    return owner
