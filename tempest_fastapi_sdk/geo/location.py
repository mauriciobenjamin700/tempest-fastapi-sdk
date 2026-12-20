"""Where a row is in Brazil: its city and state, checked against the IBGE.

* :class:`BRLocationMixin` — ``city``, ``state`` and ``city_ibge_code``
  columns for a model (a user, a store), filled by
  :meth:`~BRLocationMixin.set_br_location`, which resolves the city in the
  municipalities the SDK ships and refuses one the state does not have.
* :class:`BRLocationSchema` — the same check at the API edge: an unknown
  city answers ``422``, a known one comes back with the official spelling.
* :func:`br_location_distribution` — how many rows per state and per city,
  in two ``GROUP BY`` queries, for a map
  (:func:`~tempest_fastapi_sdk.geo.render_br_map_svg`) or a report.

Brazil only: the state is one of the 27 federative units and the city one
of the 5571 municipalities. Nothing here makes a request.

Since 1.3.5 (#1104) the schemas, :class:`UnknownMunicipalityError` and
:func:`resolve_br_municipality` are re-exported from
:mod:`tempest_geo.location` (the same objects); the SQLAlchemy edge —
:class:`BRLocationMixin` and :func:`br_location_distribution` — stays here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import Integer, String, func, select
from sqlalchemy.orm import Mapped, mapped_column
from tempest_geo.location import BR_CITY_MAX_LENGTH as BR_CITY_MAX_LENGTH
from tempest_geo.location import BRCityCountSchema as BRCityCountSchema
from tempest_geo.location import (
    BRLocationDistributionSchema as BRLocationDistributionSchema,
)
from tempest_geo.location import BRLocationSchema as BRLocationSchema
from tempest_geo.location import BRStateCountSchema as BRStateCountSchema
from tempest_geo.location import UnknownMunicipalityError as UnknownMunicipalityError
from tempest_geo.location import resolve_br_municipality as resolve_br_municipality
from tempest_geo.municipalities import Municipality, municipality_by_ibge_code

from tempest_fastapi_sdk.utils.locations import UFEnum

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql.elements import ColumnElement


class BRLocationMixin:
    """Mixin adding a Brazilian city and state to a model.

    Mix it into a concrete model alongside
    :class:`~tempest_fastapi_sdk.BaseModel` (or ``BaseUserModel``)::

        class UserModel(BRLocationMixin, BaseUserModel):
            __tablename__ = "users"

    The three columns are nullable, so an existing table gains them with a
    plain migration and old rows stay valid until they are filled. ``state``
    and ``city_ibge_code`` are indexed: they are what
    :func:`br_location_distribution` groups by.

    Write through :meth:`set_br_location`, which stores the official
    spelling and the IBGE code; assigning the columns by hand skips the
    check and leaves the row off the city map when the code is missing.

    Attributes:
        city (str | None): The official IBGE name of the city.
        state (str | None): The state's two-letter acronym (``"SP"``).
        city_ibge_code (int | None): The city's seven-digit IBGE code.
    """

    city: Mapped[str | None] = mapped_column(
        String(BR_CITY_MAX_LENGTH),
        nullable=True,
        doc="Official IBGE name of the city.",
    )
    state: Mapped[str | None] = mapped_column(
        String(2),
        nullable=True,
        index=True,
        doc="Two-letter acronym of the Brazilian state.",
    )
    city_ibge_code: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
        doc="Seven-digit IBGE code of the city.",
    )

    def set_br_location(
        self, city: str, state: UFEnum | str, *, typo_cutoff: float | None = None
    ) -> Municipality:
        """Set the city and state, checked against the IBGE municipalities.

        Args:
            city (str): The city name, in any case and with or without
                accents.
            state (UFEnum | str): The state, as enum or acronym.
            typo_cutoff (float | None): Accept a near spelling at this
                similarity or above (see :func:`resolve_br_municipality`).

        Returns:
            Municipality: The municipality stored.

        Raises:
            UnknownMunicipalityError: When the state has no such
                municipality; the row is left unchanged.
        """
        municipality = resolve_br_municipality(city, state, typo_cutoff=typo_cutoff)
        self.city = municipality.name
        self.state = municipality.uf.value
        self.city_ibge_code = municipality.ibge_code
        return municipality

    def clear_br_location(self) -> None:
        """Forget the city and state."""
        self.city = None
        self.state = None
        self.city_ibge_code = None

    def br_municipality(self) -> Municipality | None:
        """Return the stored city's municipality record.

        Returns:
            Municipality | None: The record, or ``None`` when no IBGE code
            is stored.
        """
        if self.city_ibge_code is None:
            return None
        return municipality_by_ibge_code(self.city_ibge_code)


async def br_location_distribution(
    session: AsyncSession,
    model: type[BRLocationMixin],
    *,
    where: ColumnElement[bool] | None = None,
    city_limit: int | None = None,
) -> BRLocationDistributionSchema:
    """Count a model's rows per state and per city.

    Three aggregate queries — the total, a ``GROUP BY state`` and a
    ``GROUP BY city_ibge_code`` — so the cost does not grow with the number
    of rows loaded into Python. A code the shipped municipalities do not
    know (a row written by hand) is left out of ``cities``.

    Args:
        session (AsyncSession): The session to query on.
        model (type[BRLocationMixin]): A model with the mixin's columns.
        where (ColumnElement[bool] | None): An extra filter
            (``UserModel.is_active.is_(True)``).
        city_limit (int | None): Keep only the largest cities; ``None``
            keeps all.

    Returns:
        BRLocationDistributionSchema: The counts.

    Raises:
        TypeError: When ``model`` does not have the mixin's columns.
    """
    columns: Any = model
    for name in ("state", "city_ibge_code"):
        if not hasattr(columns, name):
            raise TypeError(f"{model.__name__} has no {name!r}; mix BRLocationMixin in")
    total_query = select(func.count()).select_from(columns)
    state_query = (
        select(columns.state, func.count())
        .where(columns.state.is_not(None))
        .group_by(columns.state)
    )
    city_query = (
        select(columns.city_ibge_code, func.count())
        .where(columns.city_ibge_code.is_not(None))
        .group_by(columns.city_ibge_code)
    )
    if where is not None:
        total_query = total_query.where(where)
        state_query = state_query.where(where)
        city_query = city_query.where(where)
    total = int((await session.execute(total_query)).scalar_one())
    states = sorted(
        (
            BRStateCountSchema(state=str(state), count=int(count))
            for state, count in (await session.execute(state_query)).all()
        ),
        key=lambda entry: (-entry.count, entry.state),
    )
    cities: list[BRCityCountSchema] = []
    for code, count in (await session.execute(city_query)).all():
        municipality = municipality_by_ibge_code(int(code))
        if municipality is None:
            continue
        cities.append(
            BRCityCountSchema(
                city_ibge_code=municipality.ibge_code,
                city=municipality.name,
                state=municipality.uf.value,
                latitude=municipality.coordinate.latitude,
                longitude=municipality.coordinate.longitude,
                count=int(count),
            )
        )
    cities.sort(key=lambda entry: (-entry.count, entry.city))
    if city_limit is not None:
        cities = cities[:city_limit]
    located = sum(entry.count for entry in states)
    return BRLocationDistributionSchema(
        total=total,
        located=located,
        unlocated=total - located,
        states=states,
        cities=cities,
    )


__all__: list[str] = [
    "BR_CITY_MAX_LENGTH",
    "BRCityCountSchema",
    "BRLocationDistributionSchema",
    "BRLocationMixin",
    "BRLocationSchema",
    "BRStateCountSchema",
    "UnknownMunicipalityError",
    "br_location_distribution",
    "resolve_br_municipality",
]
