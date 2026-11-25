"""Spindle's Resonance interface (presentation layer only).

Nothing in this package changes request handling, delivery, Twitch, queue
storage or moderation. Views read existing state through read-only adapters
and call the existing handlers on the main window.
"""
