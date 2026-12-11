"""Claudechestra core: plan, approve and execute tasks written as markdown notes."""

import importlib.metadata

from claudechestra.interfaces import CheckContext, CheckedSkill, ModuleRef

__version__ = importlib.metadata.version("claudechestra-core")

__all__ = ["CheckContext", "CheckedSkill", "ModuleRef", "__version__"]
