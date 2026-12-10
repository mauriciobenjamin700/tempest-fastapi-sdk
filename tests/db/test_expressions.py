"""Tests for the F() / Q() expression wrappers on BaseRepository."""

import pytest
from sqlalchemy import Integer, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.db import F, Q
from tempest_fastapi_sdk.exceptions import InvalidFilterValueException


class Item(BaseModel):
    __tablename__ = "item_expr_test"

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


@pytest.fixture
def repo(session: AsyncSession) -> BaseRepository[Item]:
    return BaseRepository(session, model=Item)


async def _seed(repo: BaseRepository[Item]) -> None:
    await repo.add_all(
        [
            Item(name="a", status="open", stock=10, priority=1),
            Item(name="b", status="pending", stock=5, priority=8),
            Item(name="c", status="closed", stock=0, priority=3),
        ]
    )


class TestF:
    async def test_atomic_decrement(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        item = await repo.first({"name": "a"})
        assert item is not None

        await repo.bulk_update({"id": item.id}, {"stock": F("stock") - 1})

        refreshed = await repo.get_by_id(item.id)
        assert refreshed.stock == 9

    async def test_reflected_operand(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        item = await repo.first({"name": "a"})
        assert item is not None

        # 100 - stock (stock was 10) → 90
        await repo.bulk_update({"id": item.id}, {"stock": 100 - F("stock")})

        refreshed = await repo.get_by_id(item.id)
        assert refreshed.stock == 90

    async def test_column_times_column(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        item = await repo.first({"name": "b"})  # stock=5, priority=8
        assert item is not None

        await repo.bulk_update({"id": item.id}, {"stock": F("stock") * F("priority")})

        refreshed = await repo.get_by_id(item.id)
        assert refreshed.stock == 40


class TestQ:
    async def test_or(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q(status="open") | Q(status="closed"))
        assert {r.name for r in rows} == {"a", "c"}

    async def test_and(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q(status="pending") & Q(priority__gte=5))
        assert {r.name for r in rows} == {"b"}

    async def test_not(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=~Q(status="open"))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_comparison_suffix(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q(priority__gte=3))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_combined_with_filters_dict(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        # filters (stock >= 5) AND where (open OR closed) → only "a"
        rows = await repo.list(
            {"stock__gte": 5}, where=Q(status="open") | Q(status="closed")
        )
        assert {r.name for r in rows} == {"a"}

    async def test_count_and_exists_with_where(
        self, repo: BaseRepository[Item]
    ) -> None:
        await _seed(repo)
        assert await repo.count(where=Q(status="open") | Q(status="pending")) == 2
        assert await repo.exists({}, where=Q(priority__gte=8)) is True
        assert await repo.exists({}, where=Q(priority__gte=99)) is False

    async def test_empty_q_is_noop(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q())
        assert len(rows) == 3

    async def test_delete_many_with_where(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        deleted = await repo.delete_many({}, where=Q(status="closed"))
        assert deleted == 1
        assert await repo.count() == 2


class TestSuffixOperators:
    async def test_in(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q(status__in=["open", "closed"]))
        assert {r.name for r in rows} == {"a", "c"}

    async def test_notin(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q(status__notin=["open"]))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_contains(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        rows = await repo.list(where=Q(status__contains="end"))  # pending
        assert {r.name for r in rows} == {"b"}

    async def test_startswith_endswith(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        starts = await repo.list(where=Q(status__startswith="op"))
        ends = await repo.list(where=Q(status__endswith="sed"))  # closed
        assert {r.name for r in starts} == {"a"}
        assert {r.name for r in ends} == {"c"}

    async def test_isnull(self, repo: BaseRepository[Item]) -> None:
        await _seed(repo)
        # stock is non-nullable, so IS NULL matches nothing and IS NOT
        # NULL matches all — exercises both branches of the clause.
        assert await repo.count(where=Q(stock__isnull=True)) == 0
        assert await repo.count(where=Q(stock__isnull=False)) == 3

    async def test_operators_via_filter_dict(self, repo: BaseRepository[Item]) -> None:
        # The same operators work through the plain dict-filter path.
        await _seed(repo)
        rows = await repo.list({"status__in": ["open", "pending"]})
        assert {r.name for r in rows} == {"a", "b"}
        assert await repo.count({"status__startswith": "clo"}) == 1


class TestMembershipCollections:
    """``in`` / ``notin`` and bare membership accept any non-string iterable."""

    async def test_suffix_in_accepts_set(self, repo: BaseRepository[Item]) -> None:
        """A ``set`` passed to ``__in`` matches by membership, no list cast."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__in={"open", "closed"}))
        assert {r.name for r in rows} == {"a", "c"}

    async def test_suffix_in_accepts_tuple(self, repo: BaseRepository[Item]) -> None:
        """A ``tuple`` passed to ``__in`` matches by membership."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__in=("open", "pending")))
        assert {r.name for r in rows} == {"a", "b"}

    async def test_suffix_in_accepts_generator(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A one-shot generator is materialized once and still matches."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__in=(s for s in ("open", "closed"))))
        assert {r.name for r in rows} == {"a", "c"}

    async def test_suffix_notin_accepts_frozenset(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A ``frozenset`` passed to ``__notin`` excludes its members."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__notin=frozenset({"open"})))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_bare_filter_set_is_membership(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A ``set`` value on a plain (non-suffix) filter becomes an ``IN``."""
        await _seed(repo)
        rows = await repo.list({"status": {"open", "closed"}})
        assert {r.name for r in rows} == {"a", "c"}

    async def test_bare_filter_generator_is_membership(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A generator value on a plain filter is materialized into an ``IN``."""
        await _seed(repo)
        rows = await repo.list({"status": (s for s in ["open", "pending"])})
        assert {r.name for r in rows} == {"a", "b"}

    async def test_bare_string_filter_stays_equality(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A plain ``str`` value is equality, never a character-wise ``IN``."""
        await _seed(repo)
        rows = await repo.list({"status": "open"})
        assert {r.name for r in rows} == {"a"}


class TestExtendedOperators:
    """``not_in`` / ``between`` / ``iexact`` / ``like`` / ``ilike`` suffixes."""

    async def test_not_in_alias(self, repo: BaseRepository[Item]) -> None:
        """``__not_in`` behaves exactly like ``__notin``."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__not_in={"open"}))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_between_inclusive(self, repo: BaseRepository[Item]) -> None:
        """``__between`` matches the inclusive ``[lo, hi]`` range."""
        await _seed(repo)
        rows = await repo.list(where=Q(stock__between=(0, 5)))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_between_via_filter_dict(self, repo: BaseRepository[Item]) -> None:
        """``__between`` also works through the plain dict-filter path."""
        await _seed(repo)
        rows = await repo.list({"priority__between": [2, 5]})
        assert {r.name for r in rows} == {"c"}

    async def test_between_ill_formed_is_refused(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A ``between`` value that is not a two-item pair is refused, not dropped."""
        await _seed(repo)
        with pytest.raises(InvalidFilterValueException) as exc:
            await repo.list(where=Q(stock__between=[1]))
        assert exc.value.details["filter"] == "stock__between"
        assert len(await repo.list()) == 3

    async def test_in_with_a_scalar_matches_a_single_value(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A scalar in ``in`` wraps to a one-item list, as it always did."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__in="open"))
        assert {r.name for r in rows} == {"a"}

    async def test_notin_with_a_scalar_excludes_a_single_value(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A scalar in ``notin`` wraps too, instead of raising."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__notin="open"))
        assert {r.name for r in rows} == {"b", "c"}

    async def test_refused_value_is_bounded_in_the_detail(
        self, repo: BaseRepository[Item]
    ) -> None:
        """A large value is truncated in ``details``, not echoed whole."""
        await _seed(repo)
        huge = [1] * 500
        with pytest.raises(InvalidFilterValueException) as exc:
            await repo.list(where=Q(stock__between=huge))
        rendered = exc.value.details["value"]
        assert isinstance(rendered, str)
        assert len(rendered) <= 67
        assert rendered.endswith("...")

    async def test_iexact_is_case_insensitive(self, repo: BaseRepository[Item]) -> None:
        """``__iexact`` matches ignoring case, unlike plain equality."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__iexact="OPEN"))
        assert {r.name for r in rows} == {"a"}

    async def test_like_uses_raw_wildcards(self, repo: BaseRepository[Item]) -> None:
        """``__like`` matches with the caller's own wildcards, un-escaped.

        Case-sensitivity of ``LIKE`` is backend-defined (SQLite is
        case-insensitive for ASCII, PostgreSQL is case-sensitive), so this
        asserts only the raw-wildcard behaviour, which is portable.
        """
        await _seed(repo)
        rows = await repo.list(where=Q(status__like="%pen"))
        assert {r.name for r in rows} == {"a"}

    async def test_ilike_is_case_insensitive_raw(
        self, repo: BaseRepository[Item]
    ) -> None:
        """``__ilike`` uses raw wildcards but ignores case."""
        await _seed(repo)
        rows = await repo.list(where=Q(status__ilike="OP%"))
        assert {r.name for r in rows} == {"a"}
