"""DataTable: render a list of Pydantic schemas as an HTML table.

Re-exported from :mod:`tempestweb.ssr_kit.components.table` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.table``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.table import CellAlign as CellAlign
from tempestweb.ssr_kit.components.table import CellRenderer as CellRenderer
from tempestweb.ssr_kit.components.table import DataTable as DataTable
from tempestweb.ssr_kit.components.table import TableColumn as TableColumn

__all__: list[str] = [
    "CellAlign",
    "CellRenderer",
    "DataTable",
    "TableColumn",
]
