"""Tests for pure-Python decimal spatial grid tiling."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

import tempest_fastapi_sdk
from tempest_fastapi_sdk.geo import (
    DEFAULT_GRID_DECIMAL_PLACES,
    BoundingBox,
    Coordinate,
    GridCellSchema,
    cell_for,
    generate_grid,
    neighbor_cells,
    round_to_grid,
)


class TestGridCellSchema:
    def test_is_frozen_and_hashable(self) -> None:
        """``GridCellSchema`` is immutable and usable as a ``set``/``dict`` key."""
        cell = GridCellSchema(latitude=Decimal("-23.55"), longitude=Decimal("-46.63"))
        duplicate = GridCellSchema(
            latitude=Decimal("-23.55"),
            longitude=Decimal("-46.63"),
        )
        other = GridCellSchema(latitude=Decimal("-23.54"), longitude=Decimal("-46.63"))

        with pytest.raises(ValidationError):
            cell.latitude = Decimal("-23.56")  # type: ignore[misc]

        cells_set: set[GridCellSchema] = {cell, duplicate, other}
        assert len(cells_set) == 2
        cache: dict[GridCellSchema, str] = {cell: "sp"}
        assert cache[duplicate] == "sp"

    def test_to_coordinate_returns_float_coordinate(self) -> None:
        """``to_coordinate`` converts Decimal fields into a ``Coordinate``."""
        cell = GridCellSchema(latitude=Decimal("-23.55"), longitude=Decimal("-46.63"))
        coord = cell.to_coordinate()
        assert coord == Coordinate(latitude=-23.55, longitude=-46.63)

    @pytest.mark.parametrize(
        ("lat", "lon"),
        [
            (Decimal("-90.01"), Decimal("0")),
            (Decimal("90.01"), Decimal("0")),
            (Decimal("0"), Decimal("-180.01")),
            (Decimal("0"), Decimal("180.01")),
            (Decimal("NaN"), Decimal("0")),
            (Decimal("Infinity"), Decimal("0")),
            (Decimal("0"), Decimal("-Infinity")),
        ],
    )
    def test_rejects_out_of_range_or_non_finite_values(
        self,
        lat: Decimal,
        lon: Decimal,
    ) -> None:
        """WGS84 bounds and ``allow_inf_nan=False`` are enforced on construction."""
        with pytest.raises(ValidationError):
            GridCellSchema(latitude=lat, longitude=lon)


class TestRoundToGrid:
    def test_default_decimal_places_is_two(self) -> None:
        """Default grid precision is 2 decimal places (~1.11 km per step)."""
        assert DEFAULT_GRID_DECIMAL_PLACES == 2

    @pytest.mark.parametrize(
        ("value", "places", "expected"),
        [
            (-23.5505, 2, Decimal("-23.55")),
            (-23.555, 2, Decimal("-23.56")),
            (23.555, 2, Decimal("23.56")),
            (Decimal("-46.635"), 2, Decimal("-46.64")),
            (Decimal("12.345"), 2, Decimal("12.35")),
            (-0.001, 2, Decimal("0.00")),
            (0.001, 2, Decimal("0.00")),
            (-23.5, 0, Decimal("-24")),
            (23.5, 0, Decimal("24")),
            (-5.0892, 3, Decimal("-5.089")),
        ],
    )
    def test_rounds_half_up_without_negative_zero(
        self,
        value: float | Decimal,
        places: int,
        expected: Decimal,
    ) -> None:
        """``round_to_grid`` uses ``ROUND_HALF_UP`` and normalizes ``-0.00``."""
        result = round_to_grid(value, decimal_places=places)
        assert result == expected
        assert str(result) == str(expected)

    def test_rejects_negative_decimal_places(self) -> None:
        """Negative precision raises ``ValueError``."""
        with pytest.raises(ValueError, match="decimal_places"):
            round_to_grid(-23.55, decimal_places=-1)

    @pytest.mark.parametrize(
        "value",
        [
            float("nan"),
            float("inf"),
            float("-inf"),
            Decimal("NaN"),
            Decimal("Infinity"),
        ],
    )
    def test_rejects_non_finite_values(self, value: float | Decimal) -> None:
        """Non-finite inputs raise ``ValueError``."""
        with pytest.raises(ValueError, match="finite"):
            round_to_grid(value)


class TestCellFor:
    def test_quantizes_coordinate(self) -> None:
        """``cell_for`` snaps a ``Coordinate`` to its ``GridCellSchema``."""
        coord = Coordinate(latitude=-23.5505, longitude=-46.6333)
        assert cell_for(coord) == GridCellSchema(
            latitude=Decimal("-23.55"),
            longitude=Decimal("-46.63"),
        )
        assert cell_for(coord, decimal_places=3) == GridCellSchema(
            latitude=Decimal("-23.551"),
            longitude=Decimal("-46.633"),
        )

    def test_rejects_negative_decimal_places(self) -> None:
        """Negative precision raises ``ValueError``."""
        with pytest.raises(ValueError, match="decimal_places"):
            cell_for(Coordinate(latitude=0.0, longitude=0.0), decimal_places=-1)


class TestGenerateGrid:
    def test_covers_bbox_southwest_to_northeast_without_drift(self) -> None:
        """Cells sweep SW -> NE in exact ``Decimal`` steps with no duplicates."""
        bbox = BoundingBox(
            min_latitude=-23.56,
            max_latitude=-23.54,
            min_longitude=-46.65,
            max_longitude=-46.63,
        )
        cells = generate_grid(bbox, decimal_places=2)
        expected = [
            GridCellSchema(latitude=Decimal("-23.56"), longitude=Decimal("-46.65")),
            GridCellSchema(latitude=Decimal("-23.56"), longitude=Decimal("-46.64")),
            GridCellSchema(latitude=Decimal("-23.56"), longitude=Decimal("-46.63")),
            GridCellSchema(latitude=Decimal("-23.55"), longitude=Decimal("-46.65")),
            GridCellSchema(latitude=Decimal("-23.55"), longitude=Decimal("-46.64")),
            GridCellSchema(latitude=Decimal("-23.55"), longitude=Decimal("-46.63")),
            GridCellSchema(latitude=Decimal("-23.54"), longitude=Decimal("-46.65")),
            GridCellSchema(latitude=Decimal("-23.54"), longitude=Decimal("-46.64")),
            GridCellSchema(latitude=Decimal("-23.54"), longitude=Decimal("-46.63")),
        ]
        assert cells == expected
        assert len(set(cells)) == len(cells)

    def test_avoids_binary_float_drift_at_0_1_step(self) -> None:
        """``0.1 + 0.1 + 0.1`` reaches ``0.3`` exactly instead of missing the edge."""
        bbox = BoundingBox(
            min_latitude=0.1,
            max_latitude=0.3,
            min_longitude=-0.1,
            max_longitude=0.1,
        )
        cells = generate_grid(bbox, decimal_places=1)
        assert len(cells) == 9
        assert cells[0] == GridCellSchema(
            latitude=Decimal("0.1"),
            longitude=Decimal("-0.1"),
        )
        assert cells[1] == GridCellSchema(
            latitude=Decimal("0.1"),
            longitude=Decimal("0.0"),
        )
        assert str(cells[1].longitude) == "0.0"
        assert cells[-1] == GridCellSchema(
            latitude=Decimal("0.3"),
            longitude=Decimal("0.1"),
        )

    def test_single_point_bbox_returns_single_cell(self) -> None:
        """A degenerate zero-area bbox yields its single containing cell."""
        bbox = BoundingBox(
            min_latitude=-5.089,
            max_latitude=-5.089,
            min_longitude=-42.802,
            max_longitude=-42.802,
        )
        assert generate_grid(bbox) == [
            GridCellSchema(latitude=Decimal("-5.09"), longitude=Decimal("-42.80"))
        ]

    @pytest.mark.parametrize(
        "bbox",
        [
            BoundingBox(
                min_latitude=-23.54,
                max_latitude=-23.56,
                min_longitude=-46.65,
                max_longitude=-46.63,
            ),
            BoundingBox(
                min_latitude=-23.56,
                max_latitude=-23.54,
                min_longitude=-46.63,
                max_longitude=-46.65,
            ),
        ],
    )
    def test_rejects_inverted_bbox(self, bbox: BoundingBox) -> None:
        """Inverted latitude or longitude bounds raise ``ValueError``."""
        with pytest.raises(ValueError, match="bbox"):
            generate_grid(bbox)

    def test_rejects_negative_decimal_places(self) -> None:
        """Negative precision raises ``ValueError``."""
        bbox = BoundingBox(
            min_latitude=0.0,
            max_latitude=0.0,
            min_longitude=0.0,
            max_longitude=0.0,
        )
        with pytest.raises(ValueError, match="decimal_places"):
            generate_grid(bbox, decimal_places=-1)


class TestNeighborCells:
    def test_returns_nine_cells_ordered_sw_to_ne(self) -> None:
        """An interior cell returns itself plus all 8 surrounding cells."""
        center = GridCellSchema(latitude=Decimal("-23.55"), longitude=Decimal("-46.63"))
        neighbors = neighbor_cells(center)
        assert len(neighbors) == 9
        assert len(set(neighbors)) == 9
        assert center in neighbors
        assert neighbors[0] == GridCellSchema(
            latitude=Decimal("-23.56"),
            longitude=Decimal("-46.64"),
        )
        assert neighbors[4] == center
        assert neighbors[-1] == GridCellSchema(
            latitude=Decimal("-23.54"),
            longitude=Decimal("-46.62"),
        )

    @pytest.mark.parametrize(
        ("lat", "lon", "expected_count"),
        [
            (Decimal("90.00"), Decimal("0.00"), 6),
            (Decimal("-90.00"), Decimal("0.00"), 6),
            (Decimal("0.00"), Decimal("180.00"), 6),
            (Decimal("0.00"), Decimal("-180.00"), 6),
            (Decimal("90.00"), Decimal("180.00"), 4),
            (Decimal("-90.00"), Decimal("-180.00"), 4),
        ],
    )
    def test_omits_out_of_bounds_neighbors(
        self,
        lat: Decimal,
        lon: Decimal,
        expected_count: int,
    ) -> None:
        """Neighbors beyond WGS84 bounds are excluded rather than invalid."""
        cell = GridCellSchema(latitude=lat, longitude=lon)
        neighbors = neighbor_cells(cell, decimal_places=2)
        assert len(neighbors) == expected_count
        assert cell in neighbors
        assert all(
            Decimal("-90") <= n.latitude <= Decimal("90")
            and Decimal("-180") <= n.longitude <= Decimal("180")
            for n in neighbors
        )

    def test_rejects_negative_decimal_places(self) -> None:
        """Negative precision raises ``ValueError``."""
        cell = GridCellSchema(latitude=Decimal("0.00"), longitude=Decimal("0.00"))
        with pytest.raises(ValueError, match="decimal_places"):
            neighbor_cells(cell, decimal_places=-1)


class TestRootLazyExports:
    def test_grid_symbols_reexported_at_package_root(self) -> None:
        """All new grid symbols resolve lazily from ``tempest_fastapi_sdk``."""
        assert (
            tempest_fastapi_sdk.geo.DEFAULT_GRID_DECIMAL_PLACES
            == DEFAULT_GRID_DECIMAL_PLACES
        )
        assert tempest_fastapi_sdk.geo.GridCellSchema is GridCellSchema
        assert tempest_fastapi_sdk.geo.round_to_grid is round_to_grid
        assert tempest_fastapi_sdk.geo.cell_for is cell_for
        assert tempest_fastapi_sdk.geo.generate_grid is generate_grid
        assert tempest_fastapi_sdk.geo.neighbor_cells is neighbor_cells
