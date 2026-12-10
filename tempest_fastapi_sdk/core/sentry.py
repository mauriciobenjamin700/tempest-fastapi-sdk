"""A Sentry ``before_send`` that redacts credentials by value.

Sentry's ``EventScrubber`` hides a value by the **name of its key**. A
credential that has no key of its own passes through: with stack-frame
variables on, the ASGI ``scope`` shows up in the frame's ``vars`` with its
headers as a list of pairs, rendered ``["b'authorization'", "b'Bearer
eyJ...'"]``, and the token reaches Sentry in clear text.
:func:`make_sentry_before_send` builds a ``before_send`` that runs a
:class:`~tempest_fastapi_sdk.core.RedactionPolicy` over every string of the
event, at any depth, in place, so the event keeps its shape.

Nothing here imports ``sentry_sdk``: the callback only needs the event's
shape, a mapping.
"""

from collections.abc import Mapping, MutableMapping
from typing import Final, Protocol

from tempest_fastapi_sdk.core.redaction import SECRET_KEY_PATTERN, RedactionPolicy

SENTRY_FILTERED: Final[str] = "[Filtered]"
"""The marker the default Sentry policy writes in place of a secret.

It is the text Sentry's own ``EventScrubber`` writes, so a value hidden by
key name and one hidden by value read the same in the Sentry UI.
"""

SENTRY_META_KEY: Final[str] = "_meta"
"""The top-level event key :func:`make_sentry_before_send` leaves alone.

``sentry-sdk`` 2.x puts its annotations there, keyed by the path of the
annotated value: a truncated frame variable named ``token`` yields
``_meta.exception.values.0.stacktrace.frames.1.vars.token`` holding
``{"": {"rem": [...]}}``. It carries no event data, and redacting it by key
would turn that annotation into a string.
"""


class SentryBeforeSend(Protocol):
    """What :func:`make_sentry_before_send` returns.

    Generic in the event type, so it is accepted wherever ``sentry_sdk``
    expects ``Callable[[Event, Hint], Event | None]``: the event comes back
    as the same object and the same type, never ``None`` — redaction does
    not drop events.
    """

    def __call__[E: Mapping[str, object]](self, event: E, hint: object, /) -> E:
        """Redact ``event`` in place and return it.

        Args:
            event (E): The event ``sentry_sdk`` is about to send.
            hint (object): Sentry's hint dict. Not used.

        Returns:
            E: ``event`` itself, redacted.
        """
        ...


def make_sentry_before_send(policy: RedactionPolicy | None = None) -> SentryBeforeSend:
    """Build a Sentry ``before_send`` that redacts credentials by value.

    Every string of the event — exception messages, breadcrumb messages,
    frame ``vars`` at any depth, request data — goes through ``policy``'s
    text patterns and ``key=value`` rule, and every mapping key ``policy``
    deems sensitive has its value replaced, all through
    :meth:`RedactionPolicy.redact_in_place`: no depth limit, the event
    mutated where it stands, tuples and ``bytes`` kept as such. The top-level
    :data:`SENTRY_META_KEY` annotations are skipped.

    Pass it as ``sentry_sdk.init(before_send=make_sentry_before_send())``.
    It runs after Sentry's own scrubber and adds to it; it does not replace
    it.

    Args:
        policy (RedactionPolicy | None): What to redact. ``None`` uses the
            default keys and patterns (e-mail, ``Bearer``, JWT, the SDK's
            capability URLs) plus :data:`SECRET_KEY_PATTERN`, written as
            :data:`SENTRY_FILTERED`.

    Returns:
        SentryBeforeSend: The callback. It returns the event it was given,
        never ``None``.

    Examples:
        >>> before_send = make_sentry_before_send()
        >>> event = {"message": "Authorization: Bearer abc123"}
        >>> before_send(event, {})["message"]
        'Authorization: [Filtered]'
    """
    active = policy or RedactionPolicy(
        extra_patterns=(SECRET_KEY_PATTERN,), replacement=SENTRY_FILTERED
    )

    def before_send[E: Mapping[str, object]](event: E, hint: object, /) -> E:
        """Redact ``event`` in place, leaving its ``_meta`` alone.

        Args:
            event (E): The event ``sentry_sdk`` is about to send.
            hint (object): Sentry's hint dict. Not used.

        Returns:
            E: ``event`` itself, redacted.
        """
        if not isinstance(event, MutableMapping):
            return active.redact_in_place(event)
        meta = event.pop(SENTRY_META_KEY, None)
        active.redact_in_place(event)
        if meta is not None:
            event[SENTRY_META_KEY] = meta
        return event

    return before_send


__all__: list[str] = [
    "SENTRY_FILTERED",
    "SENTRY_META_KEY",
    "SentryBeforeSend",
    "make_sentry_before_send",
]
