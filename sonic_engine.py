import os
import time
import numpy as np
import sounddevice as sd
from scipy.io import wavfile

import config


class SonicEngine:

    def __init__(
        self,
        sample_rate: int    = 44100,
        block_size: int     = 512,
        master_volume: float = 0.55,
        sounds_dir: str     = "sounds",
    ):
        self.sample_rate   = int(sample_rate)
        self.block_size    = int(block_size)
        self.master_volume = float(master_volume)
        self.sounds_dir    = sounds_dir

        self.activity_source = None
        self.stream          = None
        self.requested_stop  = False
        self.session_start   = time.time()

        self.loops = {}
        self._load_loops()

        self.playhead      = {k: 0.0 for k in self.loops}
        self.current_gains = {k: 0.0 for k in self.loops}
        self.target_gains  = {k: 0.0 for k in self.loops}

        self.smoothed_activity = 0.0
        self.flow_score        = 0.0
        self.has_typed         = False
        self.stuck_start       = 0.0
        self.current_bpm       = float(config.TEMPO_BPM)
        self.pulse_phase       = 0.0


    def _load_loops(self):
        for name in ["background", "drum", "soft", "noise"]:
            path = os.path.join(self.sounds_dir, f"{name}.wav")
            if not os.path.exists(path):
                raise FileNotFoundError(
                    f"Missing: {path}\n"
                    f"Put background.wav / drum.wav / soft.wav / noise.wav in '{self.sounds_dir}/'"
                )
            sr, data = wavfile.read(path)

            if data.dtype == np.int16:
                data = data.astype(np.float32) / 32768.0
            elif data.dtype == np.int32:
                data = data.astype(np.float32) / 2147483648.0
            else:
                data = data.astype(np.float32)

            if sr != self.sample_rate:
                n0 = len(data)
                n1 = int(n0 * self.sample_rate / sr)
                xs = np.linspace(0, n0 - 1, n1)
                if data.ndim == 2:
                    res = np.zeros((n1, data.shape[1]), dtype=np.float32)
                    for ch in range(data.shape[1]):
                        res[:, ch] = np.interp(xs, np.arange(n0), data[:, ch])
                    data = res
                else:
                    data = np.interp(xs, np.arange(n0), data).astype(np.float32)

            self.loops[name] = data


    def _read_varispeed(self, name: str, frames: int, speed: float) -> np.ndarray:
        """Linear-interpolation varispeed loop reader. Returns (frames, 2)."""
        x   = self.loops[name]
        L   = len(x)
        if L < 2:
            return np.zeros((frames, 2), dtype=np.float32)

        stereo = (x.ndim == 2 and x.shape[1] >= 2)
        out    = np.zeros((frames, 2), dtype=np.float32)
        ph     = float(self.playhead[name])
        spd    = float(speed)

        for i in range(frames):
            i0  = int(ph) % L
            i1  = (i0 + 1) % L
            f   = ph - int(ph)
            if stereo:
                s = (1.0 - f) * x[i0, :2] + f * x[i1, :2]
                out[i, 0] = s[0]; out[i, 1] = s[1]
            else:
                mono = x[:, 0] if x.ndim == 2 else x
                s    = (1.0 - f) * mono[i0] + f * mono[i1]
                out[i, 0] = s; out[i, 1] = s
            ph += spd

        self.playhead[name] = ph % L
        return out


    def _tempo_ratio(self, bpm: float) -> float:
        return float(bpm) / float(config.TEMPO_BPM)

    def _clamp_speed(self, s: float) -> float:
        return float(np.clip(s, config.PLAYBACK_SPEED_MIN, config.PLAYBACK_SPEED_MAX))

    def _advance_pulse(self, frames: int, bpm: float):
        inc = (float(bpm) / 60.0) / float(self.sample_rate)
        self.pulse_phase = (self.pulse_phase + frames * inc) % 1.0

    def _pulse(self, phase: float) -> float:
        return 0.5 * (1.0 + np.sin(2.0 * np.pi * phase))


    def _update_targets(
        self,
        activity: float,
        jitter: float,
        fatigue: float,
        stuck: bool,
        user_bpm: float,
        paced_bpm: float,
        now: float,
    ):
        """
        Map current signals to per-layer target gains and playback speeds.

        Key design:
          - drum speed driven by PACED BPM (ahead of user → entrainment)
          - drum gain and pulse depth driven by JITTER (groove clarity)
          - noise driven by jitter + stuck
          - soft emerges only in sustained low-jitter flow (reward)
        """
        prog = float(np.clip(
            (now - self.session_start) / float(config.SESSION_DURATION_SECONDS),
            0.0, 1.0
        ))

        self.smoothed_activity = 0.10 * activity + 0.90 * self.smoothed_activity
        if self.smoothed_activity > 0.15:
            self.has_typed = True

        tempo_norm = float(np.clip(
            (user_bpm - config.BPM_MIN) / max(1e-6, config.BPM_MAX - config.BPM_MIN),
            0.0, 1.0
        ))


        pacing_lead_factor = float(np.clip(1.0 - fatigue * 0.85, 0.15, 1.0))


        fatigue_bg_boost   = fatigue * 0.08
        fatigue_drum_scale = 1.0 - fatigue * 0.40
        fatigue_soft_boost = fatigue * 0.15


        in_flow = (
            self.smoothed_activity > 0.40
            and not stuck
            and tempo_norm > 0.35
            and jitter < 0.40
        )
        self.flow_score = (
            min(1.0, self.flow_score + 0.010) if in_flow
            else max(0.0, self.flow_score - 0.016)
        )


        bg = 0.13 + 0.11 * prog + 0.04 * float(np.clip(
            (self.smoothed_activity - 0.2) / 0.8, 0.0, 1.0
        )) + fatigue_bg_boost


        drum_base = 0.38 * (
            0.55 * float(np.clip((self.smoothed_activity - 0.10) / 0.70, 0.0, 1.0))
            + 0.45 * float(np.clip((tempo_norm - 0.10) / 0.80, 0.0, 1.0))
        )
        drum = drum_base * (1.0 - jitter * config.JITTER_DRUM_SUPPRESS) * fatigue_drum_scale


        soft_base = float(np.clip((self.flow_score - 0.25) / 0.75, 0.0, 1.0))
        soft = (0.36 * (0.75 * soft_base + 0.25 * tempo_norm)) + fatigue_soft_boost


        noise = jitter * config.JITTER_NOISE_BOOST * float(
            np.clip((self.smoothed_activity - 0.05) / 0.50, 0.0, 1.0)
        )

        if stuck:
            if self.stuck_start == 0.0:
                self.stuck_start = now
            ramp = float(np.clip((now - self.stuck_start) / 6.0, 0.0, 1.0))
            noise  = max(noise, 0.09 + 0.25 * ramp)
            drum  *= 0.28
            soft  *= 0.12
        else:
            self.stuck_start = 0.0

        if not self.has_typed:
            drum = min(drum, 0.03)
            soft = min(soft, 0.03)


        total = bg + drum + soft + noise
        cap   = 0.82
        if total > cap:
            scale = cap / total
            drum *= scale; soft *= scale; noise *= scale

        self.target_gains["background"] = float(bg)
        self.target_gains["drum"]       = float(drum)
        self.target_gains["soft"]       = float(soft)
        self.target_gains["noise"]      = float(noise)


        paced_ratio = self._tempo_ratio(paced_bpm)
        user_ratio  = self._tempo_ratio(user_bpm)


        effective_drum_ratio = 1.0 + (paced_ratio - 1.0) * pacing_lead_factor
        sp_bg = self._clamp_speed(1.0 + config.BACKGROUND_SPEED_FOLLOW * (user_ratio - 1.0))
        sp_dr = self._clamp_speed(effective_drum_ratio)
        sp_sf = self._clamp_speed(1.0 + config.SOFT_SPEED_FOLLOW       * (user_ratio - 1.0))
        sp_nz = self._clamp_speed(1.0 + config.NOISE_SPEED_FOLLOW      * (user_ratio - 1.0))

        return sp_bg, sp_dr, sp_sf, sp_nz, tempo_norm, jitter

    def _smooth_gains(self):
        for name, alpha in (
            ("background", config.GAIN_SMOOTH_BG),
            ("drum",       config.GAIN_SMOOTH_DRUM),
            ("soft",       config.GAIN_SMOOTH_SOFT),
            ("noise",      config.GAIN_SMOOTH_NOISE),
        ):
            self.current_gains[name] = (
                alpha * self.target_gains[name]
                + (1.0 - alpha) * self.current_gains[name]
            )


    def audio_callback(self, outdata, frames, time_info, status):
        now = time.time()

        activity  = 0.0
        jitter    = 0.5
        fatigue   = 0.0
        stuck     = False
        user_bpm  = float(config.TEMPO_BPM)
        paced_bpm = float(config.TEMPO_BPM)

        if self.activity_source is not None:
            try:
                activity = float(self.activity_source.get_activity_score())
            except Exception:
                pass
            try:
                stuck = bool(self.activity_source.get_stuck_state())
            except Exception:
                pass
            try:
                user_bpm = float(self.activity_source.get_current_bpm())
            except Exception:
                pass
            try:
                paced_bpm = float(self.activity_source.get_paced_bpm())
            except Exception:
                paced_bpm = user_bpm + config.PACING_LEAD_BPM
            try:
                jitter = float(self.activity_source.get_jitter())
            except Exception:
                pass
            try:
                fatigue = float(self.activity_source.get_fatigue())
            except Exception:
                fatigue = 0.0

        self.current_bpm = user_bpm

        sp_bg, sp_dr, sp_sf, sp_nz, tempo_norm, jitter = self._update_targets(
            activity, jitter, fatigue, stuck, user_bpm, paced_bpm, now
        )
        self._smooth_gains()


        self._advance_pulse(frames, paced_bpm)
        pulse = self._pulse(self.pulse_phase)


        clarity = float(np.clip(1.0 - jitter, 0.0, 1.0))

        drum_depth = (
            config.DRUM_PULSE_DEPTH_MAX * clarity
            * float(np.clip((tempo_norm - 0.10) / 0.90, 0.0, 1.0))
        )
        soft_depth = (
            config.SOFT_PULSE_DEPTH_MAX * (0.3 + 0.7 * clarity)
            * float(np.clip((tempo_norm - 0.05) / 0.95, 0.0, 1.0))
        )
        bg_depth = (
            config.BACKGROUND_PULSE_DEPTH_MAX * 0.5
            * float(np.clip((tempo_norm - 0.20) / 0.80, 0.0, 1.0))
        )

        drum_pulse_gain = (1.0 - drum_depth) + drum_depth * pulse
        soft_pulse_gain = (1.0 - soft_depth) + soft_depth * (pulse * 0.85 + 0.15)
        bg_pulse_gain   = (1.0 - bg_depth)   + bg_depth   * (pulse * 0.60 + 0.40)


        noise_pulse_gain = 1.0
        if stuck and self.current_gains["noise"] > 1e-4:
            off  = self._pulse((self.pulse_phase + 0.5) % 1.0)
            d    = config.NOISE_OFFBEAT_DEPTH
            noise_pulse_gain = (1.0 - d) + d * off


        out = np.zeros((frames, 2), dtype=np.float32)
        out += self._read_varispeed("background", frames, sp_bg) * (
            self.current_gains["background"] * bg_pulse_gain)
        out += self._read_varispeed("drum",       frames, sp_dr) * (
            self.current_gains["drum"] * drum_pulse_gain)
        out += self._read_varispeed("soft",       frames, sp_sf) * (
            self.current_gains["soft"] * soft_pulse_gain)
        out += self._read_varispeed("noise",      frames, sp_nz) * (
            self.current_gains["noise"] * noise_pulse_gain)


        minutes     = (now - self.session_start) / 60.0
        progressive = min(1.0 + config.PROGRESSIVE_GAIN_RATE * minutes, config.PROGRESSIVE_GAIN_MAX)
        out        *= progressive

        out *= self.master_volume
        out  = np.tanh(out)

        if self.requested_stop:
            fade_len = min(frames, int(0.4 * self.sample_rate))
            fade     = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
            out[:fade_len, 0] *= fade
            out[:fade_len, 1] *= fade

        outdata[:, :] = out


    def start(self, activity_source):
        self.activity_source = activity_source
        self.stream = sd.OutputStream(
            channels=2,
            callback=self.audio_callback,
            samplerate=self.sample_rate,
            blocksize=self.block_size,
        )
        self.stream.start()

    def request_stop(self):
        self.requested_stop = True
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
