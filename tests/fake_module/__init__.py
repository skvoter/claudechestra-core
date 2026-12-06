"""A minimal valid module package used by the loader tests and the end-to-end test."""

from claudechestra import ModuleRef
from tests.fake_module.settings import FakeSettings

module = ModuleRef(package="tests.fake_module", settings_model=FakeSettings)
