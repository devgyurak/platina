"""The test kit for applications (design 4.12, 11.11).

A use case is a function: a unit test calls it with ``Entity.stub(...)`` rows and looks at the
result with ``r.updated(...)``, ``r.inserted(...)``, ``r.removed(...)`` and ``r.events``. What is
here is for the rest: :class:`TestApp` runs an app on a database of the test's own,
``platina.testing.plugin`` has the pytest fixtures that make one, and
``platina.testing.strategies`` draws rows with Hypothesis.
"""

from platina.core.changes.assertions import Add, Updated
from platina.testing.app import Stats, TestApp
from platina.testing.looking import compiled, contents

__all__ = ["Add", "Stats", "TestApp", "Updated", "compiled", "contents"]
