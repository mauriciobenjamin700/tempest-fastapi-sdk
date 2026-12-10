"""Auth primitives measured in-process: password hashing, tokens, counters.

Two suites. ``auth_password`` times bcrypt through ``PasswordUtils`` — slow
on purpose, so it runs few operations — and compares running it on the
event loop with handing it to a thread, which is the difference between a
login that stalls every other request of the worker and one that does not.
``auth_primitives`` times the cheap per-request pieces: JWT encode and
decode, opaque-token hashing, and the in-memory rate-limit store with one
key and with a fresh key per call.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Mapping

from scripts.bench.ops_runner import bench_op
from scripts.bench.scenario import OpResult, Suite
from scripts.bench.scenarios.auth import FORGED_TOKEN, SECRET, VALID_TOKEN
from tempest_fastapi_sdk.api import MemoryRateLimitStore
from tempest_fastapi_sdk.utils import (
    JWTUtils,
    PasswordUtils,
    hash_opaque_token,
    verify_opaque_token,
)

AREA: str = "auth"
PASSWORD: str = "correct horse battery staple"
"""Plaintext every bcrypt operation hashes or checks."""

BCRYPT_ROUNDS: int = 12
"""``PasswordUtils``' default cost factor."""

THREADS: int = 4
"""Operations in flight for the concurrency comparison."""


async def password(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Time bcrypt hash, verify and dummy verify, on the loop and in threads.

    Args:
        env (Mapping[str, str]): Service env (unused).
        quick (bool): Smoke size.

    Returns:
        list[OpResult]: One result per operation.
    """
    n = 10 if quick else 200
    passwords = PasswordUtils(rounds=BCRYPT_ROUNDS)
    stored = passwords.hash(PASSWORD)
    passwords.dummy_verify(PASSWORD)
    note = (
        f"bcrypt rounds={BCRYPT_ROUNDS}, CPU-bound by design; "
        f"n={n} is enough for a stable p50, not for p99"
    )

    async def hash_op(index: int) -> object:
        """Hash the plaintext once."""
        return passwords.hash(PASSWORD)

    async def verify_op(index: int) -> object:
        """Check the plaintext against the stored hash."""
        return passwords.verify(PASSWORD, stored)

    async def dummy_op(index: int) -> object:
        """Spend the unknown-account verify."""
        return passwords.dummy_verify(PASSWORD)

    async def verify_thread_op(index: int) -> object:
        """Check the plaintext in a worker thread."""
        return await asyncio.to_thread(passwords.verify, PASSWORD, stored)

    return [
        await bench_op(AREA, "bcrypt hash", hash_op, operations=n, warmup=1, note=note),
        await bench_op(
            AREA, "bcrypt verify", verify_op, operations=n, warmup=1, note=note
        ),
        await bench_op(
            AREA,
            "bcrypt dummy_verify (unknown account)",
            dummy_op,
            operations=n,
            warmup=1,
            note=note,
        ),
        await bench_op(
            AREA,
            f"bcrypt verify on the event loop, {THREADS} in flight",
            verify_op,
            operations=n,
            concurrency=THREADS,
            warmup=1,
            note=f"{note}; how UserAuthService.login calls it",
        ),
        await bench_op(
            AREA,
            f"bcrypt verify via asyncio.to_thread, {THREADS} in flight",
            verify_thread_op,
            operations=n,
            concurrency=THREADS,
            warmup=1,
            note=f"{note}; bcrypt releases the GIL",
        ),
    ]


async def primitives(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Time JWT, opaque-token and in-memory rate-limit operations.

    Args:
        env (Mapping[str, str]): Service env (unused).
        quick (bool): Smoke size.

    Returns:
        list[OpResult]: One result per operation.
    """
    n = 5_000 if quick else 200_000
    tokens = JWTUtils(SECRET)
    opaque_plain = "bench-opaque-token-0123456789abcdef"
    opaque_hash = hash_opaque_token(opaque_plain)
    payload: dict[str, object] = {"sub": "user-1", "typ": "access"}

    async def encode_op(index: int) -> object:
        """Sign a small payload."""
        return tokens.encode(payload)

    async def decode_op(index: int) -> object:
        """Verify and decode the valid token."""
        return tokens.decode(VALID_TOKEN)

    async def decode_forged_op(index: int) -> object:
        """Reject the forged token without raising."""
        return tokens.decode_or_none(FORGED_TOKEN)

    async def opaque_op(index: int) -> object:
        """Hash and compare an opaque token."""
        return verify_opaque_token(opaque_plain, opaque_hash)

    one_key = MemoryRateLimitStore()

    async def one_key_op(index: int) -> object:
        """Count one hit on the shared key."""
        return await one_key.hit("ip:127.0.0.1", 100_000_000, 1.0)

    many_keys = MemoryRateLimitStore()

    async def many_keys_op(index: int) -> object:
        """Count one hit on a key never seen before."""
        return await many_keys.hit(f"ip:10.0.{index}", 100, 0.001)

    results = [
        await bench_op(AREA, "JWTUtils.encode (HS256)", encode_op, operations=n),
        await bench_op(AREA, "JWTUtils.decode (valid)", decode_op, operations=n),
        await bench_op(
            AREA,
            "JWTUtils.decode_or_none (bad signature)",
            decode_forged_op,
            operations=n,
        ),
        await bench_op(AREA, "verify_opaque_token", opaque_op, operations=n),
        await bench_op(
            AREA,
            "MemoryRateLimitStore.hit, one key",
            one_key_op,
            operations=n,
            note="window 1 s, limit never reached",
        ),
    ]
    distinct = await bench_op(
        AREA,
        "MemoryRateLimitStore.hit, new key per call",
        many_keys_op,
        operations=n,
        warmup=0,
    )
    await asyncio.sleep(0.01)
    await many_keys.hit("ip:probe", 100, 0.001)
    retained = len(many_keys._buckets)
    results.append(
        dataclasses.replace(
            distinct,
            note=(
                f"window 1 ms; {retained} buckets still held after every "
                "window expired (one per key ever seen)"
            ),
        )
    )
    return results


SUITES: list[Suite] = [
    Suite(
        name="auth_password",
        area=AREA,
        description="PasswordUtils bcrypt hash/verify, loop vs thread",
        runner="scripts.bench.suites.auth:password",
    ),
    Suite(
        name="auth_primitives",
        area=AREA,
        description="JWT encode/decode, opaque token, memory rate-limit store",
        runner="scripts.bench.suites.auth:primitives",
    ),
]

__all__: list[str] = ["SUITES"]
