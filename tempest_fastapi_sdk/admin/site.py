"""Admin site registry — analog of ``django.contrib.admin.AdminSite``."""

from __future__ import annotations

from types import ModuleType
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.dashboard import MetricCard
from tempest_fastapi_sdk.admin.i18n import (
    ADMIN_LOCALES,
    DEFAULT_ADMIN_LOCALE,
    AdminLocale,
    admin_text,
)
from tempest_fastapi_sdk.admin.location_map import BRLocationMap
from tempest_fastapi_sdk.admin.metrics import MetricsArea
from tempest_fastapi_sdk.admin.theme import AdminTheme

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tempest_fastapi_sdk.db.model import BaseModel


def _slug_of(target: str | type[BaseModel]) -> str:
    """Resolve an admin lookup key to its slug.

    Args:
        target (str | type[BaseModel]): A slug, or a model class.

    Returns:
        str: ``target`` itself, or the model's table name.
    """
    return target if isinstance(target, str) else target.get_table_name()


class AdminSite:
    """Holds the set of :class:`AdminModel` configurations to expose.

    Each project instantiates one site, registers its admin
    configurations (one at a time with :meth:`register`, or all at once
    with :meth:`automap`), and passes the site to
    :func:`make_admin_router`.

    Attributes:
        title (str): Branding shown in the page ``<title>`` and the
            dashboard heading.
        brand (str | None): Optional override for the **centered**
            header brand text. Falls back to :attr:`title` when unset —
            read it through :attr:`brand_text`.
        index_subtitle (str): Optional subtitle for the dashboard.
        site_url (str | None): Optional "View site" link rendered in
            the admin header.
        theme (AdminTheme): Typed appearance overrides (colors, logo,
            favicon, font, footer, dark mode). Defaults to a stock
            :class:`AdminTheme`, so the look is unchanged when omitted.
        dashboard_cards (list[MetricCard]): Business-metric cards
            (value / trend / partition) rendered at the top of the
            dashboard, each computed from the DB on load. Distinct from
            the system CPU/RAM/disk panel.
        metrics_areas (list[MetricsArea]): Indicator pages generated from
            a schema and a service, one card per field.
        location_maps (list[BRLocationMap]): Map pages of where a model's
            rows are in Brazil.
        locale (AdminLocale): Language of the panel's own text.
        recent_activity (int | None): Entries of the dashboard's recent
            activity feed, or ``None`` when the feed is off.
    """

    def __init__(
        self,
        title: str = "Admin",
        *,
        brand: str | None = None,
        index_subtitle: str | None = None,
        site_url: str | None = None,
        theme: AdminTheme | None = None,
        dashboard_cards: Sequence[MetricCard] = (),
        display_timezone: str | None = None,
        metrics_areas: Sequence[MetricsArea] = (),
        location_maps: Sequence[BRLocationMap] = (),
        locale: AdminLocale = DEFAULT_ADMIN_LOCALE,
        recent_activity: int | None = None,
    ) -> None:
        """Initialize the site.

        Args:
            title (str): Branding text — used in the page ``<title>``
                and the dashboard heading.
            brand (str | None): Optional text for the centered header
                brand. ``None`` (default) falls back to ``title``, so
                existing sites keep their current header. Set it to
                show a distinct name (e.g. ``"servus-backend-admin"``)
                centered at the top of every page.
            index_subtitle (str | None): Dashboard and login subtitle.
                ``None`` (default) uses the catalog's
                ``"Site administration"`` in :attr:`locale`.
            site_url (str | None): Optional outbound link rendered
                in the admin header.
            theme (AdminTheme | None): Typed appearance overrides.
                ``None`` (default) uses a stock :class:`AdminTheme`,
                leaving the look identical to earlier versions.
            dashboard_cards (Sequence[MetricCard]): Business-metric
                cards rendered on the dashboard.
            display_timezone (str | None): IANA zone every registered
                model inherits for its datetime columns — the zone the
                operator reads and types in. A model that declares its
                own keeps it. ``None`` (default) leaves everything in
                UTC. The zone belongs to the panel rather than to any
                one table, which is why it is settable here instead of
                being repeated on every :class:`AdminModel`.
            metrics_areas (Sequence[MetricsArea]): Indicator pages, each
                generated from a schema and a service method with no
                arguments, listed under "Metrics" in the sidebar. Gated by
                the ``METRICS`` surface.
            location_maps (Sequence[BRLocationMap]): Map pages listed under
                "Maps" in the sidebar, each shading Brazil by a model's row
                count per state. Gated by ``VIEW`` on that model.
            locale (AdminLocale): Language of the panel's own text —
                labels, buttons, empty states, flash messages and the
                errors the router renders (see
                :mod:`tempest_fastapi_sdk.admin.i18n`). ``"en"`` (default)
                keeps the strings the panel always had; ``"pt-BR"`` renders
                Brazilian Portuguese. Text you configure (model and field
                names, ``verbose_name``, action labels, ``title``) is shown
                as given.
            recent_activity (int | None): Show the last ``N`` changes of every
                registered model that declares ``audit_model`` on the
                dashboard, merged newest first, each linking to its row.
                ``None`` (default) leaves the feed off, because it costs
                queries on every dashboard load: one per audit table, one
                per audited model to keep only the rows the principal
                reaches, and one author lookup per distinct author. A
                model the principal may not ``VIEW`` is left out, and so is
                an entry whose row falls outside the model's ``row_scope``
                (or no longer exists, on a scoped model), label included.

        Raises:
            ValueError: When ``display_timezone`` is not a zone the
                host's tz database knows, or two ``metrics_areas`` (or two
                ``location_maps``) share a URL slug, or ``locale`` is not one
                of :data:`~tempest_fastapi_sdk.admin.i18n.ADMIN_LOCALES`,
                or ``recent_activity`` is not a positive number.
        """
        if recent_activity is not None and recent_activity < 1:
            raise ValueError(
                f"AdminSite recent_activity must be a positive number of "
                f"entries or None, got {recent_activity!r}"
            )
        self.recent_activity: int | None = recent_activity
        if locale not in ADMIN_LOCALES:
            raise ValueError(
                f"AdminSite locale {locale!r} is not one of {list(ADMIN_LOCALES)}"
            )
        self.locale: AdminLocale = locale
        self.title: str = title
        self.brand: str | None = brand
        self.index_subtitle: str = (
            admin_text(locale, "site.index_subtitle")
            if index_subtitle is None
            else index_subtitle
        )
        self.site_url: str | None = site_url
        self.theme: AdminTheme = theme or AdminTheme()
        self.dashboard_cards: list[MetricCard] = list(dashboard_cards)
        self.display_timezone: str | None = display_timezone
        self.display_tzinfo: ZoneInfo | None = None
        if display_timezone is not None:
            try:
                self.display_tzinfo = ZoneInfo(display_timezone)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(
                    f"AdminSite `display_timezone` {display_timezone!r} is not "
                    "a zone this host's tz database knows",
                ) from exc
        self.metrics_areas: list[MetricsArea] = [
            area if area.bind is None else area.bind(locale, self.display_tzinfo)
            for area in metrics_areas
        ]
        slugs = [area.slug for area in self.metrics_areas]
        duplicated = sorted({slug for slug in slugs if slugs.count(slug) > 1})
        if duplicated:
            raise ValueError(
                f"AdminSite metrics_areas share the URL slug {duplicated}; "
                "give them distinct titles or slugs"
            )
        self.location_maps: list[BRLocationMap] = list(location_maps)
        map_slugs = [entry.slug for entry in self.location_maps]
        repeated = sorted({slug for slug in map_slugs if map_slugs.count(slug) > 1})
        if repeated:
            raise ValueError(
                f"AdminSite location_maps share the URL slug {repeated}; "
                "give them distinct titles"
            )
        self._registry: dict[str, AdminModel[Any]] = {}

    @property
    def brand_text(self) -> str:
        """Return the centered header brand text.

        Returns:
            str: :attr:`brand` when set, otherwise :attr:`title`.
        """
        return self.brand or self.title

    def register(self, admin: AdminModel[Any]) -> AdminModel[Any]:
        """Register ``admin`` against its model slug.

        Example::

            site.register(AdminModel(model=UserModel))

        Args:
            admin (AdminModel[Any]): The admin configuration instance.

        Returns:
            AdminModel[Any]: The same instance (so the call can be
            chained or assigned).

        A model that declares no ``display_timezone`` of its own
        inherits the site's, so the panel reads and writes datetimes in
        one zone without every registration repeating it.

        Raises:
            ValueError: When another admin is already registered under
                the same slug.
        """
        if admin.display_timezone is None and self.display_timezone is not None:
            admin.display_timezone = self.display_timezone
            admin.display_tzinfo = self.display_tzinfo
        slug = admin.get_slug()
        if slug in self._registry:
            existing = self._registry[slug]
            raise ValueError(
                f"AdminModel for slug {slug!r} already registered "
                f"({existing.model.__name__}); refusing to overwrite with "
                f"{admin.model.__name__}"
            )
        self._registry[slug] = admin
        return admin

    def unregister(self, slug: str | type[BaseModel]) -> None:
        """Remove a previously registered admin.

        Args:
            slug (str | type[BaseModel]): The slug to drop, or the model
                class, whose table name is the slug.

        Raises:
            KeyError: When no admin is registered under ``slug``.
        """
        del self._registry[_slug_of(slug)]

    def get(self, slug: str | type[BaseModel]) -> AdminModel[Any] | None:
        """Return the admin registered under ``slug``, or ``None``.

        Example::

            site.get(UserModel)
            site.get("user")

        Args:
            slug (str | type[BaseModel]): The admin slug, or the model
                class, whose table name is the slug.

        Returns:
            AdminModel[Any] | None: The configuration instance.
        """
        return self._registry.get(_slug_of(slug))

    def require(self, slug: str | type[BaseModel]) -> AdminModel[Any]:
        """Return the admin registered under ``slug`` or raise.

        Args:
            slug (str | type[BaseModel]): The admin slug, or the model
                class, whose table name is the slug.

        Returns:
            AdminModel[Any]: The configuration instance.

        Raises:
            KeyError: When no admin matches the slug.
        """
        key = _slug_of(slug)
        admin = self._registry.get(key)
        if admin is None:
            raise KeyError(f"No admin registered for slug {key!r}")
        return admin

    @property
    def registry(self) -> dict[str, AdminModel[Any]]:
        """Return a copy of the slug→admin mapping.

        Returns:
            dict[str, AdminModel[Any]]: The current registry.
        """
        return dict(self._registry)

    def iter_models(self) -> list[AdminModel[Any]]:
        """Return registered admins ordered by display name.

        Returns:
            list[AdminModel[Any]]: Ordered admin instances.
        """
        return sorted(
            self._registry.values(),
            key=lambda admin: admin.get_verbose_name_plural().lower(),
        )

    def automap(
        self,
        source: str | ModuleType,
        *,
        exclude: Sequence[type[BaseModel] | str] = (),
        skip_registered: bool = True,
        **admin_kwargs: Any,
    ) -> list[AdminModel[Any]]:
        """Register every concrete model found under ``source`` at once.

        The batch counterpart to :meth:`register`: instead of writing
        one ``site.register(AdminModel(model=...))`` per table, point
        this at the package that holds the ORM models and every
        concrete :class:`~tempest_fastapi_sdk.BaseModel` subclass is
        wrapped in a default :class:`AdminModel` and registered.

        Example::

            site = AdminSite(title="Servus", brand="servus-backend-admin")
            site.automap("src.db.models")

        Abstract bases (``BaseUserModel`` and friends — no
        ``__tablename__``) are skipped automatically. Models you want
        configured by hand can be registered first and left out here
        with ``skip_registered=True`` (the default), or hidden entirely
        via ``exclude``.

        Args:
            source (str | ModuleType): Dotted module path (e.g.
                ``"src.db.models"``) or an already-imported
                module/package. Packages have their submodules swept
                too.
            exclude (Sequence[type[BaseModel] | str]): Models to skip —
                each entry is the model class, its class name, or its
                table name.
            skip_registered (bool): When ``True`` (default), a model
                whose slug is already registered is left untouched, so
                you can register a hand-tuned ``AdminModel`` first and
                let ``automap`` fill in the rest. When ``False``, a
                collision raises ``ValueError`` (as :meth:`register`
                does).
            **admin_kwargs (Any): Forwarded to every ``AdminModel``
                constructed here (e.g. ``page_size=50``,
                ``can_delete=False``). Applied uniformly — reach for
                per-model :meth:`register` when a model needs its own
                configuration.

        Returns:
            list[AdminModel[Any]]: The admins newly registered by this
            call, ordered by table name.

        Raises:
            ValueError: When ``skip_registered`` is ``False`` and a
                discovered model's slug is already registered.
        """
        from tempest_fastapi_sdk.admin.discovery import discover_models

        registered: list[AdminModel[Any]] = []
        for model in discover_models(source, exclude=exclude):
            admin: AdminModel[Any] = AdminModel(model=model, **admin_kwargs)
            if skip_registered and admin.get_slug() in self._registry:
                continue
            registered.append(self.register(admin))
        return registered


__all__: list[str] = [
    "AdminSite",
]
