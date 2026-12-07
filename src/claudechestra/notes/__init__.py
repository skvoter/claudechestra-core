"""Built-in module ``notes``: write new markdown notes into ``KB/notes/``.

Registered through the core's own ``claudechestra.modules`` entry point and loaded like any
installed module, so it is validated and opt-in through ``enabled_modules``.
"""

from claudechestra.interfaces import ModuleRef

module = ModuleRef(package="claudechestra.notes")
