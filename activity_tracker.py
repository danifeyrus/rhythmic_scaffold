import time
import numpy as np
from threading import Lock
from pynput import keyboard
import sys

import config


if sys.platform.startswith("win"):
    import ctypes
    _user32 = ctypes.windll.user32

    def _get_active_window_title() -> str:
        hwnd = _user32.GetForegroundWindow()
        if hwnd:
            length = _user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                _user32.GetWindowTextW(hwnd, buff, length + 1)
                return buff.value
        return ""


def typing_rate_to_bpm(rate_kps: float) -> float:
    """Piecewise-linear: keystrokes/sec → user's inferred BPM."""
    r = float(np.clip(rate_kps, 0.0, config.TYPING_RATE_MAX_CLAMP))

    if r <= config.TYPING_RATE_LOW:
        bpm = float(config.BPM_AT_LOW)
    elif r <= config.TYPING_RATE_MID:
        t = (r - config.TYPING_RATE_LOW) / (config.TYPING_RATE_MID - config.TYPING_RATE_LOW)
        bpm = config.BPM_AT_LOW + t * (config.BPM_AT_MID - config.BPM_AT_LOW)
    elif r <= config.TYPING_RATE_HIGH:
        t = (r - config.TYPING_RATE_MID) / (config.TYPING_RATE_HIGH - config.TYPING_RATE_MID)
        bpm = config.BPM_AT_MID + t * (config.BPM_AT_HIGH - config.BPM_AT_MID)
    else:
        bpm = config.BPM_AT_HIGH + (r - config.TYPING_RATE_HIGH) * 2.0

    return float(np.clip(bpm, config.BPM_MIN, config.BPM_MAX))


class ActivityTracker:
    """
    Listens to keyboard events and computes all signals
    needed by the Rhythmic Scaffold sonic engine.
    """

    def __init__(
        self,
        window_duration: float = 10.0,
        stuck_threshold: float = 0.18,
        stuck_duration: float  = 12.0,
    ):
        self.window_duration = float(window_duration)
        self.stuck_threshold = float(stuck_threshold)
        self.stuck_duration  = float(stuck_duration)

        self.timestamps: list = []
        self.lock     = Lock()
        self.listener = None
        self.running  = False

        self.low_activity_start_time = None
        self.is_currently_stuck      = False

        self.last_activity_score = 0.0
        self.activity_alpha      = 0.18


        self.smoothed_bpm = float(config.TEMPO_BPM)


        self.smoothed_paced_bpm = float(config.TEMPO_BPM)


        self.smoothed_jitter = 0.5


        self._fatigue_history: list = []
        self._last_fatigue_snapshot = 0.0
        self.smoothed_fatigue = 0.0


    def _is_allowed_window(self) -> bool:
        if not sys.platform.startswith("win"):
            return True
        try:
            title = _get_active_window_title().lower()
            return any(kw in title for kw in (
                "visual studio code", "vs code", "code",
                "pycharm", "sublime", "vim", "nvim", "terminal", "cursor"
            ))
        except Exception:
            return True

    def _prune_old(self, now: float) -> None:
        cutoff = now - self.window_duration
        self.timestamps = [t for t in self.timestamps if t > cutoff]

    def _on_key_press(self, key):
        if not self.running:
            return
        if not self._is_allowed_window():
            return
        now = time.time()
        with self.lock:
            self.timestamps.append(now)
            self._prune_old(now)


    def start(self):
        self.running  = True
        self.listener = keyboard.Listener(on_press=self._on_key_press)
        self.listener.start()

    def stop(self):
        self.running = False
        if self.listener:
            self.listener.stop()


    def get_typing_rate(self) -> float:
        now = time.time()
        with self.lock:
            self._prune_old(now)
            n = len(self.timestamps)
        rate = n / max(self.window_duration, 1e-6)
        return float(np.clip(rate, 0.0, config.TYPING_RATE_MAX_CLAMP))

    def _update_bpm(self):
        """Update both user BPM and paced groove BPM."""
        user_target = typing_rate_to_bpm(self.get_typing_rate())


        a = float(config.BPM_SMOOTHING_ALPHA)
        self.smoothed_bpm = a * user_target + (1.0 - a) * self.smoothed_bpm
        self.smoothed_bpm = float(np.clip(self.smoothed_bpm, config.BPM_MIN, config.BPM_MAX))


        lead_target = min(
            self.smoothed_bpm + config.PACING_LEAD_BPM,
            self.smoothed_bpm * config.PACING_LEAD_MAX_RATIO,
            float(config.BPM_MAX),
        )

        self.smoothed_paced_bpm = a * lead_target + (1.0 - a) * self.smoothed_paced_bpm
        self.smoothed_paced_bpm = float(np.clip(
            self.smoothed_paced_bpm, config.BPM_MIN, config.BPM_MAX
        ))

    def get_current_bpm(self) -> float:
        """User's inferred typing BPM (for display and reference)."""
        self._update_bpm()
        return float(self.smoothed_bpm)

    def get_paced_bpm(self) -> float:
        """
        Groove BPM = user BPM + pacing lead.

        This is what the drum loop actually plays at.
        It runs slightly ahead of the user's tempo to induce entrainment.

        The user unconsciously synchronises their typing to the groove —
        this is the scaffolding mechanism. They don't feel they're being
        paced; they feel the music "fits" their rhythm, just slightly
        more energetic than they currently are.

        Based on Erkut et al. (2013) and Gamelunch Mode C findings
        (Delle Monache et al., 2013): adaptive upbeat is most natural.
        """
        self._update_bpm()
        return float(self.smoothed_paced_bpm)

    def get_jitter(self) -> float:
        """
        IKI regularity: CV of inter-keystroke intervals.

        CV = std(IKIs) / mean(IKIs)

        Low  CV → metronomic typing → flow → groove stays sharp
        High CV → erratic typing   → search/stuck → groove dissolves

        This maps to groove clarity in the sonic engine:
        the user's rhythm quality is directly audible in the music texture.

        Returns float [0..1], 0 = perfectly regular, 1 = chaotic.
        """
        now = time.time()
        with self.lock:
            ts = list(self.timestamps[-config.JITTER_WINDOW_KEYS:])

        if len(ts) < 4:
            return float(self.smoothed_jitter)

        intervals = np.diff(ts)
        intervals = intervals[intervals < 2.0]

        if len(intervals) < 3:
            return float(self.smoothed_jitter)

        mean_iki = float(np.mean(intervals))
        if mean_iki < 1e-6:
            return float(self.smoothed_jitter)

        cv = float(np.std(intervals)) / mean_iki
        raw = float(np.clip(cv / config.JITTER_CV_MAX, 0.0, 1.0))

        a = float(config.JITTER_SMOOTHING_ALPHA)
        self.smoothed_jitter = a * raw + (1.0 - a) * self.smoothed_jitter

        return float(self.smoothed_jitter)

    def get_fatigue(self) -> float:
        """
        Session-level fatigue estimate. Returns float [0..1].
        0 = fresh and capable, 1 = significantly fatigued, needs rest.

        Unlike activity/jitter which are moment-to-moment, fatigue is
        a SLOW signal that accumulates over the session. It captures:

          1. Jitter trend — is rhythm quality degrading over time?
             Tired fingers lose motor precision (Fitts & Posner, 1967).

          2. Activity burst duration — are flow periods getting shorter?
             Cognitive fatigue reduces sustained attention capacity.

          3. BPM ceiling decline — is peak typing speed dropping?
             This is a proxy for reduced motor output capacity.

        When fatigue is high, the system should NOT push harder —
        it should lower pacing lead and support recovery, not demand more.
        This is the human-factor awareness: sometimes the right thing
        is to help someone slow down, not speed up.

        Grounded in: sustained attention literature and motor fatigue
        research — repetitive motor tasks show IKI variance increase
        and peak speed decline as fatigue accumulates.
        """
        now = time.time()


        if (now - self._last_fatigue_snapshot) >= 5.0 and self.last_activity_score > 0.05:
            self._fatigue_history.append((
                now,
                float(self.last_activity_score),
                float(self.smoothed_jitter),
                float(self.smoothed_bpm),
            ))
            self._last_fatigue_snapshot = now

            cutoff = now - 600.0
            self._fatigue_history = [x for x in self._fatigue_history if x[0] > cutoff]

        if len(self._fatigue_history) < 6:

            return float(self.smoothed_fatigue)

        snapshots = self._fatigue_history[-24:]
        times     = np.array([s[0] for s in snapshots])
        acts      = np.array([s[1] for s in snapshots])
        jits      = np.array([s[2] for s in snapshots])
        bpms      = np.array([s[3] for s in snapshots])


        t = (times - times[0]) / max(times[-1] - times[0], 1.0)

        fatigue_signals = []


        if len(t) >= 4:
            jit_slope = float(np.polyfit(t, jits, 1)[0])

            jit_fatigue = float(np.clip(jit_slope / 0.30, 0.0, 1.0))
            fatigue_signals.append(jit_fatigue * 0.45)


        if len(t) >= 4:
            act_slope = float(np.polyfit(t, acts, 1)[0])

            act_fatigue = float(np.clip(-act_slope / 0.40, 0.0, 1.0))
            fatigue_signals.append(act_fatigue * 0.30)


        if len(self._fatigue_history) >= 12:
            early_bpms = np.array([s[3] for s in self._fatigue_history[:6]])
            late_bpms  = np.array([s[3] for s in self._fatigue_history[-6:]])
            bpm_drop   = float(np.mean(early_bpms) - np.mean(late_bpms))

            bpm_fatigue = float(np.clip(bpm_drop / 15.0, 0.0, 1.0))
            fatigue_signals.append(bpm_fatigue * 0.25)

        if not fatigue_signals:
            return float(self.smoothed_fatigue)

        raw_fatigue = sum(fatigue_signals)


        alpha = 0.08
        self.smoothed_fatigue = alpha * raw_fatigue + (1.0 - alpha) * self.smoothed_fatigue

        return float(np.clip(self.smoothed_fatigue, 0.0, 1.0))

    def get_activity_score(self) -> float:
        """Smoothed keystroke density. ~30 keys/10s ≈ 1.0."""
        now = time.time()
        with self.lock:
            self._prune_old(now)
            n = len(self.timestamps)

        max_expected = 30.0 * (self.window_duration / 10.0)
        max_expected = max(5.0, max_expected)
        raw = float(np.clip(n / max_expected, 0.0, 1.0))

        self.last_activity_score = (
            self.activity_alpha * raw
            + (1.0 - self.activity_alpha) * self.last_activity_score
        )

        self._update_bpm()
        self.get_jitter()
        self.get_fatigue()

        return float(self.last_activity_score)

    def get_stuck_state(self) -> bool:
        score = self.get_activity_score()
        now   = time.time()

        if score < self.stuck_threshold:
            if self.low_activity_start_time is None:
                self.low_activity_start_time = now
            elif (now - self.low_activity_start_time) >= self.stuck_duration:
                self.is_currently_stuck = True
        else:
            self.low_activity_start_time = None
            self.is_currently_stuck      = False

        return bool(self.is_currently_stuck)
