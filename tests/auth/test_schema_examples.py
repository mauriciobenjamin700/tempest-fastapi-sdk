"""The token examples shown on ``/docs`` are values the field accepts.

``PasswordResetConfirmSchema.token`` and ``EmailChangeConfirmSchema.token``
published a 13-character example next to ``min_length=16``, so "Try it out"
answered ``422`` with the value the page itself had filled in.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.auth import (
    EmailChangeConfirmSchema,
    PasswordResetConfirmSchema,
)
from tempest_fastapi_sdk.schemas import BaseSchema


@pytest.mark.parametrize(
    ("schema", "rest"),
    [
        (PasswordResetConfirmSchema, {"new_password": "strong-pass-12-chars"}),
        (EmailChangeConfirmSchema, {}),
    ],
)
def test_the_token_example_is_accepted(
    schema: type[BaseSchema], rest: dict[str, str]
) -> None:
    examples = schema.model_fields["token"].examples

    assert examples
    for example in examples:
        schema.model_validate({"token": example, **rest})
