"""Deterministic, hash-derived randomness.

Everything random in the system is a pure function of ``(master seed, domain, path)``:

* ``derive(seed, domain, *path)`` -> 32-byte key (BLAKE2b over a typed, length-prefixed
  encoding, so ``("ab", "c")`` and ``("a", "bc")`` never collide).
* ``HashRng(key)`` -> a small counter-mode generator keyed by that key. Its state is local
  to one use (one shuffle, one decision); there is no global or long-running stream.
* ``node_draw(seed, node_key, salt)`` -> one uniform in [0, 1) for a bot decision. It
  depends only on its key, never on how many draws happened before, so replaying a deal
  with a different hero line keeps bot draws identical at identical node keys.

Only stdlib hashing is used, so outputs are stable across Python and library versions.
The algorithm is frozen per ``DERIVATION_VERSION``; golden tests pin it. Changing it
requires bumping the version (and the hand-code version) so old codes keep reproducing.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import MutableSequence
from typing import TypeVar

DERIVATION_VERSION = 1
_PERSON = b"gto-derive-v1"  # BLAKE2b personalization, <= 16 bytes
_PERSON_STREAM = b"gto-stream-v1"

SEED_BITS = 64
SEED_MAX = (1 << SEED_BITS) - 1

PathPart = int | str | bytes
T = TypeVar("T")


def new_seed() -> int:
    """The only nondeterministic entry point: a fresh 64-bit master seed."""
    return secrets.randbits(SEED_BITS)


def check_seed(seed: int) -> int:
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= SEED_MAX:
        raise ValueError(f"seed must be an int in [0, 2^{SEED_BITS}), got {seed!r}")
    return seed


def _encode(part: PathPart) -> bytes:
    if isinstance(part, bool):
        raise TypeError("bool is not a valid path part")
    if isinstance(part, int):
        body = part.to_bytes((part.bit_length() + 8) // 8 or 1, "big", signed=True)
        tag = b"i"
    elif isinstance(part, str):
        body = part.encode("utf-8")
        tag = b"s"
    elif isinstance(part, bytes):
        body = part
        tag = b"b"
    else:
        raise TypeError(f"unsupported path part type {type(part).__name__}")
    return tag + len(body).to_bytes(4, "big") + body


def derive(seed: int, domain: str, *path: PathPart) -> bytes:
    """32-byte key for (seed, domain, path)."""
    check_seed(seed)
    h = hashlib.blake2b(digest_size=32, person=_PERSON)
    h.update(_encode(DERIVATION_VERSION))
    h.update(_encode(domain))
    h.update(_encode(seed))
    h.update(_encode(len(path)))
    for part in path:
        h.update(_encode(part))
    return h.digest()


class HashRng:
    """Counter-mode generator: block i = BLAKE2b(key=key, msg=i), 64 bits per block."""

    __slots__ = ("_key", "_counter")

    def __init__(self, key: bytes) -> None:
        if len(key) < 16:
            raise ValueError("key must be at least 16 bytes")
        self._key = key[:64]
        self._counter = 0

    def next_u64(self) -> int:
        h = hashlib.blake2b(
            self._counter.to_bytes(8, "big"), digest_size=8, key=self._key, person=_PERSON_STREAM
        )
        self._counter += 1
        return int.from_bytes(h.digest(), "big")

    def randbelow(self, n: int) -> int:
        """Unbiased integer in [0, n) by rejection sampling."""
        if n <= 0:
            raise ValueError("n must be positive")
        limit = (1 << 64) - ((1 << 64) % n)
        while True:
            x = self.next_u64()
            if x < limit:
                return x % n

    def random(self) -> float:
        """Uniform float in [0, 1) with 53 bits of precision."""
        return (self.next_u64() >> 11) / float(1 << 53)

    def shuffle(self, items: MutableSequence[T]) -> None:
        """In-place Fisher-Yates."""
        for i in range(len(items) - 1, 0, -1):
            j = self.randbelow(i + 1)
            items[i], items[j] = items[j], items[i]


def rng_for(seed: int, domain: str, *path: PathPart) -> HashRng:
    return HashRng(derive(seed, domain, *path))


# --- bot decision draws -------------------------------------------------------------------

NodeKey = tuple[str, str, int]
"""(street, position of the actor, actor's 0-based decision index on that street)."""


def node_rng(seed: int, node_key: NodeKey, salt: int = 0) -> HashRng:
    """Generator for one decision node, for when a decision needs several numbers (jitter)."""
    street, position, idx = node_key
    return rng_for(seed, "bot", street, position, idx, salt)


def node_draw(seed: int, node_key: NodeKey, salt: int = 0) -> float:
    """The primary uniform used to sample a bot's action at ``node_key``.

    ``salt`` separates resample families (e.g. the heads-up-postflop resampling in
    DESIGN.md section 5 increments it).
    """
    return node_rng(seed, node_key, salt).random()
