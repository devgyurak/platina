"""Shell: ``platina gen`` writes typed functions from ``.sql`` files (design 4.9, 8.5, ADR-0019).
Later: ``platina pull`` and the import-linter contracts."""

from platina.codegen.generate import check, generate
from platina.codegen.placeholders import placeholders

__all__ = ["check", "generate", "placeholders"]
