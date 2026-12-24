"""Turn an event into a title and a message, in the reader's language.

The sender names an event and its parameters; the text lives in a
:class:`~tempest_fastapi_sdk.exceptions.MessageCatalog` under the keys
``<event>.title`` and ``<event>.body``. An event with neither key has no
text: it is a signal for an open screen, not something to read.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Formatter
from typing import NamedTuple

from tempest_fastapi_sdk.exceptions.i18n import DEFAULT_LOCALE, MessageCatalog
from tempest_fastapi_sdk.exceptions.notifications import NotificationContentException
from tempest_fastapi_sdk.notifications.schemas import NotificationParam


class NotificationText(NamedTuple):
    """The two strings a person reads.

    Attributes:
        title (str): Heading.
        body (str): Text.
    """

    title: str
    body: str


def _placeholders(template: str) -> set[str]:
    """Return the parameter names a template asks for.

    Args:
        template (str): A ``str.format`` template.

    Returns:
        set[str]: Root names, ``{order.id}`` counting as ``order``.
    """
    return {
        name.split(".", 1)[0].split("[", 1)[0]
        for _, name, _, _ in Formatter().parse(template)
        if name is not None
    }


class NotificationTexts:
    """The notification texts of a service, by event and language.

    Attributes:
        catalog (MessageCatalog): Templates by locale.
        default_locale (str): Used when the reader's language has no text
            for the event.
    """

    def __init__(
        self,
        catalog: MessageCatalog | Mapping[str, Mapping[str, str]],
        *,
        default_locale: str = DEFAULT_LOCALE,
    ) -> None:
        """Initialize the texts.

        Args:
            catalog (MessageCatalog | Mapping[str, Mapping[str, str]]): A
                catalog, or the ``{locale: {key: template}}`` mapping to
                build one from.
            default_locale (str): Fallback language.
        """
        self.catalog: MessageCatalog = (
            catalog if isinstance(catalog, MessageCatalog) else MessageCatalog(catalog)
        )
        self.default_locale: str = default_locale

    def _render_in(
        self, event: str, params: Mapping[str, NotificationParam], locale: str
    ) -> NotificationText | None:
        """Render an event in exactly one language.

        Args:
            event (str): The event.
            params (Mapping[str, NotificationParam]): Placeholder values.
            locale (str): The language.

        Returns:
            NotificationText | None: The text, or ``None`` when this
            language has none for the event.

        Raises:
            NotificationContentException: When only the title or only the
                body exists, or a placeholder has no value.
        """
        keys = (f"{event}.title", f"{event}.body")
        templates = [self.catalog.template(key, locale) for key in keys]
        if templates == [None, None]:
            return None
        incomplete = [
            key for key, text in zip(keys, templates, strict=True) if text is None
        ]
        if incomplete:
            raise NotificationContentException(
                f"Event {event!r} has no {incomplete[0]!r} text in {locale}",
                details={"event": event, "locale": locale, "missing_text": incomplete},
            )
        needed = set[str]().union(*(_placeholders(text or "") for text in templates))
        missing = sorted(needed - set(params))
        try:
            title, body = (self.catalog.resolve(key, locale, params) for key in keys)
        except (ValueError, TypeError):
            title, body = None, None
        if missing or title is None or body is None:
            raise NotificationContentException(
                f"Event {event!r} is missing parameters: {', '.join(missing)}"
                if missing
                else f"Event {event!r} cannot be formatted with these parameters",
                details={"event": event, "locale": locale, "missing_params": missing},
            )
        return NotificationText(title, body)

    def render(
        self,
        event: str,
        params: Mapping[str, NotificationParam],
        locale: str | None = None,
    ) -> NotificationText | None:
        """Render an event for one reader.

        Args:
            event (str): The event.
            params (Mapping[str, NotificationParam]): Placeholder values.
            locale (str | None): The reader's language. ``None``, or a
                language without text for the event, reads the default.

        Returns:
            NotificationText | None: The text, or ``None`` when the event
            has none and is only a signal.

        Raises:
            NotificationContentException: When the text is incomplete or a
                placeholder has no value. The template never comes back
                with its braces in it.
        """
        if locale:
            text = self._render_in(event, params, locale)
            if text is not None:
                return text
        return self._render_in(event, params, self.default_locale)

    def check(
        self, event: str, params: Mapping[str, NotificationParam], *, required: bool
    ) -> bool:
        """Refuse parameters that would fail for some reader.

        Runs before the notification leaves the sender, over **every**
        language, because the reader's is only known at delivery and by then
        there is nobody left to tell.

        Args:
            event (str): The event.
            params (Mapping[str, NotificationParam]): Placeholder values.
            required (bool): Also refuse an event without text.

        Returns:
            bool: Whether the event has text. ``False`` is a signal.

        Raises:
            NotificationContentException: When a language cannot be
                rendered, when some language has text for the event and the
                default one does not, or ``required`` and none has.
        """
        translated = [
            locale
            for locale in self.catalog.locales
            if self._render_in(event, params, locale) is not None
        ]
        if self._render_in(event, params, self.default_locale) is not None:
            return True
        if translated:
            raise NotificationContentException(
                f"Event {event!r} has text in {', '.join(translated)} and none in "
                f"{self.default_locale}, the default_locale",
                details={"event": event, "locale": self.default_locale},
            )
        if required:
            raise NotificationContentException(
                f"Event {event!r} has no text",
                details={"event": event, "locale": self.default_locale},
            )
        return False


__all__: list[str] = ["NotificationText", "NotificationTexts"]
