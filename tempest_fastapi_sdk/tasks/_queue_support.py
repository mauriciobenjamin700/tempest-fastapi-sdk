"""Result-backend defaults and optional-import helpers for ``TaskQueue``.

Internal: the public constants stay importable from
:mod:`tempest_fastapi_sdk.tasks.queue` and :mod:`tempest_fastapi_sdk.tasks`.
"""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    Any,
    Final,
    Literal,
)

if TYPE_CHECKING:
    from taskiq import AsyncResultBackend


DEFAULT_RESULT_TTL_SECONDS: Final[int] = 86_400
"""How long a stored task result lives, in seconds.

Ported from Celery's ``result_expires``, whose default is
``timedelta(days=1)`` — read from ``celery.app.defaults.NAMESPACES``
on celery 5.6.3, not from memory.

``taskiq_redis`` itself defaults to **no** expiry
(``result_ex_time=None``, ``result_px_time=None``, ``keep_results=True``),
so every execution used to leave a permanent key. Measured against Redis
8.2.9: a result for a task returning ``None`` occupies 144 bytes with
``TTL -1``, and a once-a-minute cron writes 1440 of them a day. On a
shared Redis running ``allkeys-lru`` that growth evicts the keys of
whoever is using Redis to work — a rate limit, an idempotency marker, the
scheduler lease — while the service paying for it may never read a result
at all.

Pass ``0`` to restore the unbounded behaviour deliberately.
"""

DEFAULT_RESULT_PREFIX: Final[str] = "tempest:results"
"""Key prefix for stored task results.

``RedisAsyncResultBackend._task_name`` writes the bare task id when no
prefix is given, which made results the only keys this SDK writes without
a namespace — ``tasks/lock.py``, ``sessions/store.py``, ``queue/dedup.py``
and the response cache all carry one. Without a prefix a shared Redis
cannot even be swept for these keys, so the manual cleanup is unavailable
too.

Pass ``""`` to restore the bare task id.
"""

ResultSerializer = Literal["json", "pickle"]
"""How stored task results are encoded in Redis.

``"json"`` (the default) stores data only. ``"pickle"`` is what
``taskiq_redis`` uses on its own, and reading a pickled value runs whatever
code the stored bytes name: anyone able to write the result keys (a
co-tenant on a shared Redis, a leaked credential) gets code execution in the
process that reads the result. It stays available as an explicit opt-in for
a Redis nobody else can write.
"""

DEFAULT_RESULT_SERIALIZER: Final[ResultSerializer] = "json"
"""The result encoding used unless ``result_serializer=`` says otherwise."""


def _redis_result_backend(
    url: str,
    *,
    result_ttl_seconds: int,
    result_prefix: str,
    missing_extra_hint: str,
    result_serializer: ResultSerializer = DEFAULT_RESULT_SERIALIZER,
) -> AsyncResultBackend[Any]:
    """Build a Redis result backend with a bounded footprint.

    The values are encoded with taskiq's ``JSONSerializer`` unless
    ``result_serializer="pickle"`` asks for ``PickleSerializer``. taskiq
    turns the result into JSON-compatible data (``model_dump(mode="json")``)
    before either serializer sees it, so the value a reader gets back is the
    same under both; what changes is that decoding JSON cannot run code.

    Args:
        url (str): Redis URL the results are written to.
        result_ttl_seconds (int): Seconds a result survives; ``0`` means
            no expiry.
        result_prefix (str): Namespace for the keys; ``""`` means the
            bare task id.
        missing_extra_hint (str): The message to raise when
            ``taskiq_redis`` is absent, phrased for the caller's entry
            point.
        result_serializer (ResultSerializer): ``"json"`` (default) or the
            explicit ``"pickle"`` opt-in.

    Returns:
        AsyncResultBackend[Any]: A ``taskiq_redis.RedisAsyncResultBackend``.
        ``Any`` stays in the result type because the backend stores the
        return value of whichever task wrote it.

    Raises:
        ImportError: When ``taskiq_redis`` is not installed.
        ValueError: When ``result_serializer`` is neither ``"json"`` nor
            ``"pickle"``.
    """
    try:
        from taskiq_redis import RedisAsyncResultBackend
    except ImportError as exc:
        raise ImportError(missing_extra_hint) from exc
    from taskiq.abc.serializer import TaskiqSerializer
    from taskiq.serializers import JSONSerializer, PickleSerializer

    serializer: TaskiqSerializer
    if result_serializer == "json":
        serializer = JSONSerializer()
    elif result_serializer == "pickle":
        serializer = PickleSerializer()
    else:
        raise ValueError(
            f"result_serializer must be 'json' or 'pickle', got {result_serializer!r}"
        )
    backend: AsyncResultBackend[Any] = RedisAsyncResultBackend(
        url,
        result_ex_time=result_ttl_seconds or None,
        prefix_str=result_prefix or None,
        serializer=serializer,
    )
    return backend


def _require_taskiq() -> Any:
    """Import ``taskiq`` or raise a helpful error.

    Returns:
        Any: The ``taskiq`` module.

    Raises:
        ImportError: When the ``[tasks]`` extra is not installed.
    """
    try:
        import taskiq
    except ImportError as exc:
        raise ImportError(
            "Background tasks require the optional [tasks] extra. "
            "Install with: pip install tempest-fastapi-sdk[tasks]",
        ) from exc
    return taskiq


_TRANSPORT_EXTRAS: dict[str, tuple[str, str, str, str]] = {
    "amqp": ("RabbitMQ", "[tasks]", "Redis Streams", "redis://localhost:6379/0"),
    "redis": (
        "Redis Streams",
        "[tasks-redis]",
        "RabbitMQ",
        "amqp://guest:guest@localhost:5672/",
    ),
}
"""Per scheme family: transport, its extra, the other transport and its URL shape."""


def _missing_transport_extra(url: str, exc: ImportError, *, transport: str) -> str:
    """Explain a missing transport extra in terms of the URL that selected it.

    Args:
        url (str): The ``TASKIQ_BROKER_URL`` value that was read.
        exc (ImportError): The error the transport constructor raised.
        transport (str): ``"amqp"`` or ``"redis"`` — the scheme family.

    Returns:
        str: A message naming the setting, its masked value, the extra
        that transport needs and the URL shape of the other transport.
    """
    from tempest_fastapi_sdk.utils._url import mask_url_password

    name, extra, other, other_url = _TRANSPORT_EXTRAS[transport]
    return (
        f"TASKIQ_BROKER_URL is {mask_url_password(url)!r}, which selects "
        f"{name}, and {name} needs the {extra} extra "
        f"(pip install tempest-fastapi-sdk{extra}). For {other}, set "
        f"TASKIQ_BROKER_URL={other_url} instead; leave it empty for the "
        f"in-memory broker. Underlying error: {exc}"
    )
