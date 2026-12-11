"""A fake module with network skills (task 044): ``net.peek`` declares hosts, ``net.fetch``
also needs ``net-tool``, which the test machines don't have."""

from claudechestra import ModuleRef

module = ModuleRef(package="tests.fake_module_net")
