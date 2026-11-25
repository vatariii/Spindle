"""Motion timings and the one place that knows whether motion is reduced.

Every animation in the interface goes through `MOTION`. When motion is
reduced (Windows' animation setting, or Spindle's own choice) every change
happens instantly and covers stay still.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QObject, QVariantAnimation

from .system import reduce_motion

FAST = 200          # view switch
TEXT = 260          # text and status crossfades, rail indicator
BASE = 520          # arrivals, confirmations, cover flight and crossfade
COVER_FADE = 460    # still to motion
MODE = 450          # entering or leaving immersive
CONTROLS = 300      # immersive controls fading
FIELD = 1400        # album atmosphere
RINGS = 1500        # rings expanding once
PULSE = 1100        # placing node, needs-a-look pulses
BREATH = 2400       # Twitch reconnecting dot
IDLE_CONTROLS = 3000


class MotionHub(QObject):
    def __init__(self):
        super().__init__()
        self.preference = 'system'
        self._reduced = reduce_motion('system')

    def set_preference(self, preference: str):
        self.preference = preference
        self._reduced = reduce_motion(preference)

    def refresh(self):
        self._reduced = reduce_motion(self.preference)

    @property
    def reduced(self) -> bool:
        return self._reduced

    def ms(self, duration: int) -> int:
        return 0 if self._reduced else duration

    def run(self, parent, duration, on_value, *, start=0.0, end=1.0,
            easing=QEasingCurve.Type.OutCubic, on_done=None) -> QVariantAnimation | None:
        """Animate a value from start to end; instantly when motion is reduced."""
        if self._reduced or duration <= 0:
            on_value(end)
            if on_done:
                on_done()
            return None
        animation = QVariantAnimation(parent)
        animation.setStartValue(float(start))
        animation.setEndValue(float(end))
        animation.setDuration(duration)
        animation.setEasingCurve(easing)
        animation.valueChanged.connect(lambda v: on_value(float(v)))
        if on_done:
            animation.finished.connect(on_done)
        animation.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
        return animation


MOTION = MotionHub()
