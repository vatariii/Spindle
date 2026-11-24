"""Background delivery alpha (v0.6.0-alpha.1).

Raw ``CUIAutomation8`` / ``IUIAutomation2`` client with ``AutoSetFocus`` turned
off, scoped to the verified Apple Music window. Opt-in and disabled by default;
the existing foreground-protected path remains the default and the rollback.

What this does NOT promise: strict zero-focus safety (Apple Music still emits
foreground, focus and capture WinEvents for its own windows, which are recorded
as warnings), game or anti-cheat compatibility, full validation while minimized, or
queues longer than the small visible queues validated so far.
"""
