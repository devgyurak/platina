"""Declarations: ``Entity``, ``@value``, ``@event``, field and relation specifiers, the field
descriptors (``Column[Owner, T]`` on the class, ``T`` on the instance), the relations (``Rel`` /
``Owned``, with ``Relation`` / ``OwnedRelation`` / ``RelColumn`` on the class), ``@usecase`` / ``@step``,
``Repository`` / ``Finder``, the ``Registry`` seal builds from the app's modules and seal's pure
checks (design sections 4.2, 10.8 and 10.9; ADR-0001, ADR-0012, ADR-0014). The top of the core, an independent sibling of the engine;
it never imports ``engine`` or ``planner``. Pure.
"""
