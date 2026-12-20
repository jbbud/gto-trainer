"""Shareable hand codes.

Payload (19 bytes): version (1) | seed (8, big-endian) | settings hash (8) | checksum (2).
Encoded as 31 Crockford base32 characters, grouped in fours with hyphens, e.g.
``01AB-CDEF-...``. Decoding is case-insensitive and maps I/L -> 1 and O -> 0.

The code carries only a settings *hash*. The full settings are looked up locally (the
``settings`` table, keyed by hash). The deal itself depends only on the seed, so if the
settings row is missing the same cards can still be reproduced under default settings;
``resolve_code`` reports that case via ``settings_found=False``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from gto.rng import check_seed
from gto.settings import ScenarioSettings

CODE_VERSION = 1

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE = {c: i for i, c in enumerate(_ALPHABET)}
_DECODE.update({"I": 1, "L": 1, "O": 0})

_PAYLOAD_LEN = 1 + 8 + 8
_TOTAL_LEN = _PAYLOAD_LEN + 2
_N_CHARS = (_TOTAL_LEN * 8 + 4) // 5  # 31


class HandCodeError(ValueError):
    pass


@dataclass(frozen=True)
class HandCode:
    version: int
    seed: int
    settings_hash: bytes


def _checksum(payload: bytes) -> bytes:
    return hashlib.blake2b(payload, digest_size=2, person=b"gto-code-v1").digest()


def encode(seed: int, settings_hash: bytes, version: int = CODE_VERSION) -> str:
    check_seed(seed)
    if len(settings_hash) != 8:
        raise ValueError("settings hash must be 8 bytes")
    payload = bytes([version]) + seed.to_bytes(8, "big") + settings_hash
    raw = payload + _checksum(payload)
    n = int.from_bytes(raw, "big")
    chars = [_ALPHABET[(n >> (5 * i)) & 31] for i in range(_N_CHARS)][::-1]
    s = "".join(chars)
    return "-".join(s[i : i + 4] for i in range(0, len(s), 4))


def encode_for(seed: int, settings: ScenarioSettings) -> str:
    return encode(seed, settings.hash_bytes())


def decode(code: str) -> HandCode:
    s = code.strip().upper().replace("-", "").replace(" ", "")
    if len(s) != _N_CHARS:
        raise HandCodeError(f"hand code must have {_N_CHARS} characters, got {len(s)}")
    n = 0
    for ch in s:
        if ch not in _DECODE:
            raise HandCodeError(f"invalid character {ch!r} in hand code")
        n = (n << 5) | _DECODE[ch]
    if n >> (_TOTAL_LEN * 8):
        raise HandCodeError("hand code out of range")
    raw = n.to_bytes(_TOTAL_LEN, "big")
    payload, check = raw[:_PAYLOAD_LEN], raw[_PAYLOAD_LEN:]
    if _checksum(payload) != check:
        raise HandCodeError("hand code checksum mismatch (typo?)")
    version = payload[0]
    if version != CODE_VERSION:
        raise HandCodeError(f"unsupported hand code version {version}")
    return HandCode(
        version=version,
        seed=int.from_bytes(payload[1:9], "big"),
        settings_hash=payload[9:17],
    )


@dataclass(frozen=True)
class ResolvedCode:
    seed: int
    settings: ScenarioSettings
    settings_found: bool


def resolve_code(code: str, lookup: Callable[[bytes], ScenarioSettings | None]) -> ResolvedCode:
    """Decode and fetch settings by hash. Falls back to defaults if the hash is unknown."""
    hc = decode(code)
    settings = lookup(hc.settings_hash)
    if settings is not None:
        # Not re-hashed on purpose: settings stored under an older schema gain new fields
        # (with their defaults) when parsed, which changes the hash; the lookup key is what
        # identifies them.
        return ResolvedCode(hc.seed, settings, True)
    return ResolvedCode(hc.seed, ScenarioSettings(), False)
