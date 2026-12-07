"""Template context of one indicator area page.

Kept out of ``admin/router.py`` so the route stays a thin adapter: it
resolves the principal, hands the query values here and renders what comes
back. This module validates the period, calls the service and turns the
result into card descriptors.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, tzinfo
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.admin.dashboard import card_entry
from tempest_fastapi_sdk.admin.i18n import DEFAULT_ADMIN_LOCALE, AdminLocale
from tempest_fastapi_sdk.admin.metrics import DateRange, DateRangeError, MetricsArea

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class MetricsPage:
    """What the indicator area route renders.

    Attributes:
        context (dict[str, Any]): Template variables: ``area``, ``cards``,
            ``failed``, ``period`` (``start``/``end`` ISO strings for the
            form, or ``None`` without a filter), ``period_error`` (a
            :class:`~tempest_fastapi_sdk.admin.metrics.DateRangeProblemEnum`
            value, or ``None``) and ``max_days``.
        status_code (int): ``400`` for a refused period, ``200`` otherwise.
    """

    context: dict[str, Any] = field(default_factory=dict)
    status_code: int = 200


def today_in(zone: tzinfo | None) -> date:
    """Return today's date in ``zone``.

    Args:
        zone (tzinfo | None): The site's display timezone; ``None`` is UTC.

    Returns:
        date: The current date there.
    """
    return datetime.now(zone or UTC).date()


async def build_metrics_page(
    area: MetricsArea,
    db_session: AsyncSession,
    *,
    start: str | None,
    end: str | None,
    today: date,
    locale: AdminLocale = DEFAULT_ADMIN_LOCALE,
) -> MetricsPage:
    """Validate the period, collect the indicators and build the context.

    A refused period renders the form with the submitted values and the
    error, without calling the service, and answers ``400``. A provider or
    method that raises renders the error banner with the traceback in the
    module logger, so one broken service never turns the panel into a 500.

    Args:
        area (MetricsArea): The area being rendered.
        db_session (AsyncSession): The admin's database session.
        start (str | None): The ``?start=`` query value.
        end (str | None): The ``?end=`` query value.
        today (date): Today in the site's display timezone.
        locale (AdminLocale): The site locale, for the card labels.

    Returns:
        MetricsPage: The template context and the status code.
    """
    filter_ = area.date_range
    page = MetricsPage(
        context={
            "area": area,
            "cards": [],
            "failed": False,
            "period": None,
            "period_error": None,
            "max_days": None if filter_ is None else filter_.max_days,
        }
    )
    period: DateRange | None = None
    if filter_ is not None:
        try:
            period = filter_.resolve(start, end, today)
        except DateRangeError as exc:
            page.context["period"] = {"start": start or "", "end": end or ""}
            page.context["period_error"] = exc.problem.value
            page.status_code = 400
            return page
        page.context["period"] = {
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
        }
    try:
        result = await area.collect(db_session, period)
    except Exception:
        logger.exception(
            "Admin metrics area %r failed to collect; rendering the error",
            area.title,
        )
        page.context["failed"] = True
        return page
    cards: list[dict[str, Any]] = []
    for label, help_text, data, level in area.cards(result):
        entry = card_entry(label, help_text, data, locale=locale)
        entry["level"] = None if level is None else level.value
        cards.append(entry)
    page.context["cards"] = cards
    return page


__all__: list[str] = ["MetricsPage", "build_metrics_page", "today_in"]
