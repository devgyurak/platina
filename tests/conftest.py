"""Settings of every test."""

from hypothesis import settings

settings.register_profile("no-deadline", parent=settings(), deadline=None)
settings.load_profile("no-deadline")
"""Hypothesis fails an example that takes over 200 ms, which one does on a busy machine."""
