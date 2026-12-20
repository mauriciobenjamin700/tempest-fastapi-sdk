"""The SDK's user models are the user of the re-exported ``@requires`` (#1104).

``tempest-common`` 0.4.0 finds the user through ``register_user_type``;
the SDK registers :class:`~tempest_fastapi_sdk.authz._user_type.LazyUserBase`,
which answers against ``BaseModel`` on the first check. These tests pin the
two properties the SDK had before: ``import tempest_fastapi_sdk.authz`` does
not load SQLAlchemy, and a model class is recognized even when nothing
imported ``tempest_fastapi_sdk.db.model`` before the decoration.
"""

import subprocess
import sys

from tempest_fastapi_sdk.authz._user_type import LazyUserBase
from tempest_fastapi_sdk.db.model import BaseModel

_IMPORT_ONLY: str = """
import sys
import tempest_fastapi_sdk.authz
print("sqlalchemy" in sys.modules, "tempest_fastapi_sdk.db.model" in sys.modules)
"""

_RECOGNIZED_BEFORE_THE_MODEL_LAYER: str = """
import sys
import warnings

from tempest_fastapi_sdk.authz import requires

assert "sqlalchemy" not in sys.modules


def owner(user: "object") -> None:
    return None


from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk.db.model import BaseModel


class Account(BaseModel):
    __tablename__ = "lazy_user_type_account"
    name: Mapped[str] = mapped_column(default="x")


@requires(owner)
def handler(account: Account, other: int) -> str:
    return account.name


with warnings.catch_warnings():
    warnings.simplefilter("error")
    print(handler(Account(name="ok"), other=1))
"""


def _run(script: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_importing_authz_does_not_load_sqlalchemy() -> None:
    assert _run(_IMPORT_ONLY) == "False False"


def test_a_model_is_the_user_without_importing_the_model_layer_first() -> None:
    """The user parameter resolves to the model by annotation, not by name."""
    assert _run(_RECOGNIZED_BEFORE_THE_MODEL_LAYER) == "ok"


def test_lazy_base_answers_like_base_model() -> None:
    class _Plain:
        pass

    assert issubclass(BaseModel, LazyUserBase)
    assert not issubclass(_Plain, LazyUserBase)
    assert not isinstance(_Plain(), LazyUserBase)
