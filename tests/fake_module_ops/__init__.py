"""A second fake module for the end-to-end test: a skill that runs a command, a destructive one.

Kept apart from ``tests.fake_module`` so the loader tests of that minimal module stay as they are.
"""

from claudechestra import ModuleRef

module = ModuleRef(package="tests.fake_module_ops")
