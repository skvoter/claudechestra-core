import importlib.metadata

import claudechestra


def test_version_matches_package_metadata() -> None:
    assert claudechestra.__version__ == importlib.metadata.version("claudechestra-core")
    assert isinstance(claudechestra.__version__, str)
    assert claudechestra.__version__
