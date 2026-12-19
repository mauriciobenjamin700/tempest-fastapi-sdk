"""What ``tempest_fastapi_sdk.utils.regex`` keeps testing in the SDK.

The validators are tested in ``tempest-common`` (``tests/br/test_regex.py``),
whose objects the SDK re-exports since #1104; the re-export itself is checked
by ``tests/test_common_reexport_guard.py``. What stays here is about the SDK's
own surface: the aliases 1.0.0 removed from ``tempest_fastapi_sdk.utils``.
"""

import pytest


class TestRemovedAliases:
    @pytest.mark.parametrize("old", ["CPF", "CNPJ", "CPFOrCNPJ", "PhoneBR", "CEP"])
    def test_the_pre_0_76_names_are_gone(self, old: str) -> None:
        """The ``*Field`` aliases warned through 0.x; 1.0.0 removed them."""
        import tempest_fastapi_sdk.utils as utils
        import tempest_fastapi_sdk.utils.regex as regex

        assert not hasattr(regex, old)
        assert not hasattr(utils, old)
