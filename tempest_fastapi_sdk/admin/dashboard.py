"""Business-metric cards for the admin dashboard.

Distinct from the system panel (CPU/RAM/disk): these are value / trend /
partition cards computed from the application's own data — "orders
today", "revenue vs last week", "users by plan". Register them on the
:class:`~tempest_fastapi_sdk.admin.site.AdminSite` and they render at the
top of the dashboard.

```python
from tempest_fastapi_sdk.admin import MetricCard, MetricTrend, MetricValue


async def orders_today(session: AsyncSession) -> MetricValue:
    return MetricValue(await OrderRepo(session).count(...), unit="orders")


site = AdminSite(
    title="Shop",
    dashboard_cards=[MetricCard("Orders today", orders_today)],
)
```
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.admin.i18n import DEFAULT_ADMIN_LOCALE, AdminLocale
from tempest_fastapi_sdk.admin.series import MetricSeries, series_view

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class MetricValue:
    """A single headline number.

    Attributes:
        value (Any): The value to show (number or preformatted string).
        unit (str | None): Optional unit suffix (``"orders"``, ``"BRL"``).
    """

    value: Any
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class MetricTrend:
    """A number compared against a previous period.

    Attributes:
        value (float): The current value.
        previous (float): The value for the comparison period.
        unit (str | None): Optional unit suffix.
    """

    value: float
    previous: float
    unit: str | None = None

    @property
    def delta(self) -> float:
        """Return ``value - previous``.

        Returns:
            float: The absolute change.
        """
        return self.value - self.previous

    @property
    def pct(self) -> float | None:
        """Return the percentage change, or ``None`` when undefined.

        Returns:
            float | None: ``delta / previous * 100``; ``None`` when
            ``previous`` is zero (no baseline).
        """
        if self.previous == 0:
            return None
        return (self.value - self.previous) / self.previous * 100.0

    @property
    def direction(self) -> str:
        """Return the trend direction.

        Returns:
            str: ``"up"``, ``"down"`` or ``"flat"``.
        """
        if self.value > self.previous:
            return "up"
        if self.value < self.previous:
            return "down"
        return "flat"


@dataclass(frozen=True, slots=True)
class MetricPartition:
    """A breakdown of a total across labeled segments.

    Attributes:
        segments (list[tuple[str, float]]): ``(label, value)`` pairs.
    """

    segments: list[tuple[str, float]] = field(default_factory=list)

    @property
    def total(self) -> float:
        """Return the sum of every segment value.

        Returns:
            float: The total across segments.
        """
        return sum(value for _label, value in self.segments)


#: What a card's ``compute`` returns.
CardData = MetricValue | MetricTrend | MetricPartition | MetricSeries

#: Async function computing one card from a DB session.
CardCompute = Callable[["AsyncSession"], Awaitable[CardData]]


@dataclass(frozen=True)
class MetricCard:
    """A dashboard business-metric card.

    Attributes:
        label (str): The card heading.
        compute (CardCompute): Async function returning the card data —
            a :class:`MetricValue`, :class:`MetricTrend`,
            :class:`MetricPartition` or :class:`MetricSeries`.
        help_text (str | None): Optional sub-label shown under the value.
    """

    label: str
    compute: CardCompute
    help_text: str | None = None


def card_kind(data: CardData) -> str:
    """Return the template discriminator for a card result.

    Args:
        data (CardData): The computed card data.

    Returns:
        str: ``"value"``, ``"trend"``, ``"partition"`` or ``"series"``.
    """
    if isinstance(data, MetricSeries):
        return "series"
    if isinstance(data, MetricTrend):
        return "trend"
    if isinstance(data, MetricPartition):
        return "partition"
    return "value"


def card_entry(
    label: str,
    help_text: str | None,
    data: CardData,
    *,
    locale: AdminLocale = DEFAULT_ADMIN_LOCALE,
) -> dict[str, Any]:
    """Return the template descriptor of one computed card.

    Shared by the dashboard cards and the indicator areas, so both render
    through the same ``metric_card`` macro.

    Args:
        label (str): The card heading.
        help_text (str | None): The line under the value.
        data (CardData): The computed card data.
        locale (AdminLocale): The site locale, which formats the date labels
            of a :class:`MetricSeries`.

    Returns:
        dict[str, Any]: ``label``, ``help``, ``kind`` and the fields the
        kind needs (``value``/``unit``; ``previous``/``delta``/``pct``/
        ``direction``; ``total``/``segments``; the chart geometry of
        :func:`~tempest_fastapi_sdk.admin.series.series_view`).
    """
    entry: dict[str, Any] = {"label": label, "help": help_text}
    if isinstance(data, MetricSeries):
        entry.update(series_view(data, locale=locale))
    elif isinstance(data, MetricTrend):
        entry.update(
            kind="trend",
            value=data.value,
            previous=data.previous,
            unit=data.unit,
            delta=data.delta,
            pct=data.pct,
            direction=data.direction,
        )
    elif isinstance(data, MetricPartition):
        total = data.total
        entry.update(
            kind="partition",
            total=total,
            segments=[
                {
                    "label": label,
                    "value": value,
                    "pct": (value / total * 100.0) if total else 0.0,
                }
                for label, value in data.segments
            ],
        )
    else:
        entry.update(kind="value", value=data.value, unit=data.unit)
    return entry


__all__: list[str] = [
    "CardCompute",
    "CardData",
    "MetricCard",
    "MetricPartition",
    "MetricSeries",
    "MetricTrend",
    "MetricValue",
    "card_entry",
    "card_kind",
]
