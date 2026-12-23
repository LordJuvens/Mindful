"""
mindful.platform — Cross-platform OS integration helpers.

This subpackage isolates all platform-specific code that makes Mindful
behave as a true desktop pet:

  geometry.py     — primary screen size detection
  clickthrough.py — toggle click-through on the overlay window

All modules degrade gracefully on unsupported platforms or when the
optional platform dependency (pywin32, pyobjc) is missing.
"""
