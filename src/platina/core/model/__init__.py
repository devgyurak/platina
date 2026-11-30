"""Declarations: ``Entity``, ``@value``, ``@event``, field and relation specifiers, the field
descriptors (``Column[Owner, T]`` on the class, ``T`` on the instance), the relations (``Rel`` /
``Owned``, with ``Relation`` / ``OwnedRelation`` / ``RelColumn`` on the class), ``@usecase`` / ``@step``,
``Repository`` / ``Finder``, the mutable registry and seal's pure checks (design sections 4.2,
10.8 and 10.9; ADR-0001, ADR-0012). The top of the core, an independent sibling of the engine;
it never imports ``engine`` or ``planner``. Pure.
"""
