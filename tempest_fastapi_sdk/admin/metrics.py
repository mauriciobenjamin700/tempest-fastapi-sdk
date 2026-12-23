"""Indicator areas for the admin, generated from a schema and a service.

A :class:`~tempest_fastapi_sdk.admin.dashboard.MetricCard` computes one
number from a database session, which skips the service layer and puts one
query per card in the admin. A :class:`MetricsArea` is the other shape: the
service already knows how to collect the indicators, and returns them as a
Pydantic schema with one field per indicator. The admin builds the service,
calls the method with no arguments, and renders one card per field on a
page of its own, linked from the sidebar.

With ``date_range=DateRangeFilter(...)`` the page draws a from/to form, in
the site's ``display_timezone``, reads ``?start=&end=`` from the query
string, validates the period and calls the method with
``start=`` / ``end=`` (both :class:`datetime.date`, inclusive). A field typed
:class:`~tempest_fastapi_sdk.admin.series.MetricSeries` renders as a line or
bar chart over that period.

A :class:`Threshold` paints a numeric card green, yellow or red, so the
reader sees at a glance whether the number is healthy. The colours come
from the admin theme tokens (``--tempest-success``, ``--tempest-warning``,
``--tempest-danger``), never from a fixed hex, so light and dark stay
consistent.

```python
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.admin import AdminSite, MetricsArea, Threshold


class RideMetricsSchema(BaseModel):
    rides_created: int = Field(title="Rides created")


class RideMetricsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def collect(self) -> RideMetricsSchema:
        return RideMetricsSchema(rides_created=42)


site = AdminSite(
    metrics_areas=[
        MetricsArea(
            "Rides",
            RideMetricsSchema,
            provider=RideMetricsService,
            method="collect",
            thresholds={"rides_created": Threshold(green=100, yellow=40)},
        )
    ],
)
```
"""

from __future__ import annotations

import inspect
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta, tzinfo
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final, TypeGuard

from pydantic import BaseModel

from tempest_fastapi_sdk.admin.dashboard import (
    CardData,
    MetricPartition,
    MetricTrend,
    MetricValue,
)
from tempest_fastapi_sdk.admin.i18n import AdminLocale
from tempest_fastapi_sdk.admin.series import MetricSeries
from tempest_fastapi_sdk.core.enums import BaseStrEnum

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class MetricLevelEnum(BaseStrEnum):
    """The band a numeric indicator falls in."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"


@dataclass(frozen=True, slots=True)
class Threshold:
    """Green / yellow / red bands for one numeric indicator.

    With ``lower_is_better=False`` (the default) a value at or above
    ``green`` is green, at or above ``yellow`` is yellow, and below
    ``yellow`` is red. With ``lower_is_better=True`` the comparison flips:
    at or below ``green`` is green, at or below ``yellow`` is yellow, above
    ``yellow`` is red — "messages until the user found the route" is good
    when it is small. Both limits are inclusive on the better side.

    Attributes:
        green (float): The limit of the green band.
        yellow (float): The limit of the yellow band.
        lower_is_better (bool): Whether smaller values are healthier.

    Raises:
        ValueError: When the limits are in the wrong order for the
            direction (``green < yellow`` when higher is better, or
            ``green > yellow`` when lower is better), which would make the
            yellow band empty or inverted.
    """

    green: float
    yellow: float
    lower_is_better: bool = False

    def __post_init__(self) -> None:
        """Validate that the limits are ordered for the direction.

        Raises:
            ValueError: When the yellow band would be inverted.
        """
        if self.lower_is_better and self.green > self.yellow:
            raise ValueError(
                f"Threshold(lower_is_better=True) needs green <= yellow, got "
                f"green={self.green} yellow={self.yellow}"
            )
        if not self.lower_is_better and self.green < self.yellow:
            raise ValueError(
                f"Threshold needs green >= yellow when higher is better, got "
                f"green={self.green} yellow={self.yellow}"
            )

    def level(self, value: float) -> MetricLevelEnum:
        """Return the band ``value`` falls in.

        Args:
            value (float): The indicator's current value.

        Returns:
            MetricLevelEnum: ``GREEN``, ``YELLOW`` or ``RED``.
        """
        if self.lower_is_better:
            if value <= self.green:
                return MetricLevelEnum.GREEN
            if value <= self.yellow:
                return MetricLevelEnum.YELLOW
            return MetricLevelEnum.RED
        if value >= self.green:
            return MetricLevelEnum.GREEN
        if value >= self.yellow:
            return MetricLevelEnum.YELLOW
        return MetricLevelEnum.RED


class DateRangeProblemEnum(BaseStrEnum):
    """Why a requested period was refused."""

    INVALID_DATE = "invalid_date"
    END_BEFORE_START = "end_before_start"
    TOO_LONG = "too_long"


class DateRangeError(ValueError):
    """A period the :class:`DateRangeFilter` refuses.

    Attributes:
        problem (DateRangeProblemEnum): What is wrong with the period.
        max_days (int): The longest period the filter accepts, for the
            message.
    """

    def __init__(self, problem: DateRangeProblemEnum, max_days: int) -> None:
        """Keep the problem and the limit.

        Args:
            problem (DateRangeProblemEnum): What is wrong with the period.
            max_days (int): The longest period the filter accepts.
        """
        super().__init__(f"invalid date range: {problem.value} (max {max_days} days)")
        self.problem: DateRangeProblemEnum = problem
        self.max_days: int = max_days


@dataclass(frozen=True, slots=True)
class DateRange:
    """An inclusive period of whole days.

    Attributes:
        start (date): The first day.
        end (date): The last day, included.
    """

    start: date
    end: date

    @property
    def days(self) -> int:
        """Return how many days the period covers.

        Returns:
            int: ``end - start + 1``.
        """
        return (self.end - self.start).days + 1


def _parse_day(raw: str | None) -> date | None:
    """Parse one ``YYYY-MM-DD`` query value.

    Args:
        raw (str | None): The query value; empty or ``None`` means absent.

    Returns:
        date | None: The day, or ``None`` when absent.

    Raises:
        ValueError: When the value is present but not an ISO date.
    """
    if raw is None or not raw.strip():
        return None
    return date.fromisoformat(raw.strip())


@dataclass(frozen=True, slots=True)
class DateRangeFilter:
    """A from/to period for a :class:`MetricsArea`.

    Without ``?start=`` / ``?end=`` the period is the last ``default_days``
    days ending today, where "today" is the date in the site's
    ``display_timezone`` (UTC when unset). A missing ``end`` is today; a
    missing ``start`` is ``default_days - 1`` days before ``end``, so the
    period spans ``default_days`` days counting both ends.

    Attributes:
        default_days (int): Length of the period shown on first open,
            today included.
        max_days (int): The longest period accepted, both ends included.

    Raises:
        ValueError: When ``default_days`` is below 1 or above ``max_days``.
    """

    default_days: int = 7
    max_days: int = 90

    def __post_init__(self) -> None:
        """Validate the lengths.

        Raises:
            ValueError: On a non-positive or too long default.
        """
        if self.default_days < 1:
            raise ValueError(
                f"DateRangeFilter default_days must be >= 1, got {self.default_days}"
            )
        if self.max_days < self.default_days:
            raise ValueError(
                f"DateRangeFilter max_days ({self.max_days}) must be >= "
                f"default_days ({self.default_days})"
            )

    def resolve(self, start: str | None, end: str | None, today: date) -> DateRange:
        """Turn the ``?start=`` / ``?end=`` values into a validated period.

        Args:
            start (str | None): The ``start`` query value.
            end (str | None): The ``end`` query value.
            today (date): Today in the site's display timezone.

        Returns:
            DateRange: The period to pass to the service.

        Raises:
            DateRangeError: ``INVALID_DATE`` for a value that is not
                ``YYYY-MM-DD``, ``END_BEFORE_START`` when ``end`` precedes
                ``start``, ``TOO_LONG`` when the period exceeds ``max_days``.
        """
        try:
            first = _parse_day(start)
            last = _parse_day(end)
        except ValueError as exc:
            raise DateRangeError(
                DateRangeProblemEnum.INVALID_DATE, self.max_days
            ) from exc
        if last is None:
            last = today
        if first is None:
            first = last - timedelta(days=self.default_days - 1)
        period = DateRange(first, last)
        if last < first:
            raise DateRangeError(DateRangeProblemEnum.END_BEFORE_START, self.max_days)
        if period.days > self.max_days:
            raise DateRangeError(DateRangeProblemEnum.TOO_LONG, self.max_days)
        return period


MetricsProvider = Callable[["AsyncSession"], Any]
"""Builds the service from the admin's database session.

The service class itself fits (``RideMetricsService`` takes the session in
its ``__init__``), and so does a composition function
(``build_ride_metrics_service``). Sync or ``async``.
"""


MetricsAreaBinder = Callable[[AdminLocale, "tzinfo | None"], "MetricsArea"]
"""Rebuilds an area for the site that mounts it.

Receives the site's ``locale`` and ``display_tzinfo`` (``None`` for UTC) and
returns the area with its texts and day boundaries in them.
"""

_SLUG_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")


class _DerivedSlug(str):
    """A slug computed from the title, so a copy with a new title derives it again."""


def _slugify(title: str) -> str:
    """Return the URL slug of an area title.

    Args:
        title (str): The area title.

    Returns:
        str: Lowercase ASCII words joined by ``-``; accents are removed
        (``"Ação"`` gives ``"acao"``).

    Raises:
        ValueError: When the title has no letter or digit to build a slug.
    """
    decomposed = unicodedata.normalize("NFKD", title)
    folded = "".join(char for char in decomposed if not unicodedata.combining(char))
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    if not slug:
        raise ValueError(f"MetricsArea title {title!r} has no letter or digit")
    return slug


def _is_number(value: object) -> TypeGuard[int | float | Decimal]:
    """Return whether ``value`` is a number a threshold can compare.

    Args:
        value (object): A field value.

    Returns:
        TypeGuard[int | float | Decimal]: True for ``int``, ``float``
        and ``Decimal``; False for ``bool``, which is an ``int`` but not
        a quantity.
    """
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


@dataclass(frozen=True)
class MetricsArea:
    """A page of indicators, one card per field of ``schema``.

    Attributes:
        title (str): The page heading and the sidebar label.
        schema (type[BaseModel]): The schema the method returns. Each field
            becomes a card: ``title`` is the label (the field name when
            unset), ``description`` the line under the value. A field typed
            :class:`MetricValue`, :class:`MetricTrend`,
            :class:`MetricPartition` or :class:`MetricSeries` renders as
            that card; a number renders as a value card.
        provider (MetricsProvider): Builds the service from the admin's
            database session.
        method (str): The service method that returns ``schema``. Called
            with no arguments when ``date_range`` is ``None``, and with
            ``start=`` / ``end=`` (:class:`datetime.date`, inclusive)
            otherwise; sync or ``async``.
        thresholds (Mapping[str, Threshold]): Field name → bands. Applies to
            a number or to the current value of a :class:`MetricTrend`.
        units (Mapping[str, str]): Field name → unit shown after a number
            (``"BRL"``, ``"rides"``).
        date_range (DateRangeFilter | None): When set, the page draws a
            from/to form and the method receives the chosen period.
        slug (str): The URL segment. Empty (the default) derives it from
            ``title``, with accents removed; pass it to pin a URL.
        bind (MetricsAreaBinder | None): Called by
            :class:`~tempest_fastapi_sdk.admin.site.AdminSite` with its
            ``locale`` and display timezone; the area it returns replaces
            this one.

    Raises:
        ValueError: When ``method`` is empty, ``slug`` is not lowercase ASCII
            words joined by ``-`` or ``_``, or ``thresholds`` / ``units``
            name a field ``schema`` does not have — a typo there would
            otherwise leave the card uncoloured in silence.
    """

    title: str
    schema: type[BaseModel]
    provider: MetricsProvider
    method: str
    thresholds: Mapping[str, Threshold] = field(default_factory=dict)
    units: Mapping[str, str] = field(default_factory=dict)
    date_range: DateRangeFilter | None = None
    slug: str = ""
    bind: MetricsAreaBinder | None = None

    def __post_init__(self) -> None:
        """Derive the slug and validate the field references.

        Raises:
            ValueError: On an invalid slug, an empty method or an unknown
                field name.
        """
        if not self.slug or isinstance(self.slug, _DerivedSlug):
            object.__setattr__(self, "slug", _DerivedSlug(_slugify(self.title)))
        elif _SLUG_PATTERN.fullmatch(self.slug) is None:
            raise ValueError(
                f"MetricsArea {self.title!r}: slug {self.slug!r} must be lowercase "
                "letters and digits joined by '-' or '_'"
            )
        if not self.method:
            raise ValueError(f"MetricsArea {self.title!r} needs a method name")
        known = set(self.schema.model_fields)
        for option, names in (("thresholds", self.thresholds), ("units", self.units)):
            unknown = sorted(set(names) - known)
            if unknown:
                raise ValueError(
                    f"MetricsArea {self.title!r}: {option} name {unknown} not in "
                    f"{self.schema.__name__} fields {sorted(known)}"
                )

    async def collect(
        self, session: AsyncSession, period: DateRange | None = None
    ) -> BaseModel:
        """Build the service and call the method.

        Args:
            session (AsyncSession): The admin's database session.
            period (DateRange | None): The period to pass as ``start=`` /
                ``end=``; ``None`` calls the method with no arguments.

        Returns:
            BaseModel: What the method returned.

        Raises:
            TypeError: When the method returns something other than an
                instance of :attr:`schema`.
        """
        service = self.provider(session)
        if inspect.isawaitable(service):
            service = await service
        bound = getattr(service, self.method)
        result = (
            bound() if period is None else bound(start=period.start, end=period.end)
        )
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, self.schema):
            raise TypeError(
                f"{type(service).__name__}.{self.method}() returned "
                f"{type(result).__name__}, not {self.schema.__name__}"
            )
        return result

    def cards(
        self, result: BaseModel
    ) -> list[tuple[str, str | None, CardData, MetricLevelEnum | None]]:
        """Turn the method's result into card data, in field order.

        Args:
            result (BaseModel): An instance of :attr:`schema`.

        Returns:
            list[tuple[str, str | None, CardData, MetricLevelEnum | None]]:
            ``(label, help, data, level)`` per field; ``level`` is ``None``
            for a field with no threshold or no numeric value.
        """
        cards: list[tuple[str, str | None, CardData, MetricLevelEnum | None]] = []
        for name, info in self.schema.model_fields.items():
            value = getattr(result, name)
            data: CardData
            if isinstance(
                value, (MetricValue, MetricTrend, MetricPartition, MetricSeries)
            ):
                data = value
            else:
                data = MetricValue(value, unit=self.units.get(name))
            threshold = self.thresholds.get(name)
            level: MetricLevelEnum | None = None
            if threshold is not None:
                current = (
                    data.value if isinstance(data, (MetricValue, MetricTrend)) else None
                )
                if _is_number(current):
                    level = threshold.level(float(current))
            cards.append((info.title or name, info.description, data, level))
        return cards


__all__: list[str] = [
    "DateRange",
    "DateRangeError",
    "DateRangeFilter",
    "DateRangeProblemEnum",
    "MetricLevelEnum",
    "MetricsArea",
    "MetricsAreaBinder",
    "MetricsProvider",
    "Threshold",
]
