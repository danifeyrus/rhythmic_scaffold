"""
Rhythmic Scaffold — main
=========================
SID Master's Project

Normal run (come sempre):
    python main.py

Con musica + salva metriche:
    python main.py save P01_music.csv

Senza musica + salva metriche:
    python main.py silence P01_silence.csv
"""

import csv
import time
import signal
import sys

import config
from activity_tracker import ActivityTracker
from sonic_engine import SonicEngine


def _bar(v: float, w: int = 10) -> str:
    n = int(round(float(np.clip(v, 0.0, 1.0)) * w))
    return "█" * n + "·" * (w - n)


try:
    import numpy as np
except ImportError:
    def _bar(v, w=10):
        n = int(round(max(0.0, min(1.0, v)) * w))
        return "█" * n + "·" * (w - n)


def signal_handler(sig, frame):
    print("\n\nStopping...")
    try: tracker.stop()
    except Exception: pass
    try: engine.request_stop()
    except Exception: pass
    if csv_file:
        try: csv_file.close()
        except Exception: pass
    sys.exit(0)


def main():
    global tracker, engine, csv_file


    with_music = True
    csv_file   = None
    csv_writer = None

    if len(sys.argv) == 3:
        mode       = sys.argv[1]
        csv_path   = sys.argv[2]
        with_music = (mode != "silence")
        csv_file   = open(csv_path, "w", newline="")
        csv_writer = csv.writer(csv_file)
        csv_writer.writerow([
            "time_s", "state",
            "activity", "jitter", "fatigue",
            "user_bpm", "groove_bpm", "stuck"
        ])
        label = "WITH MUSIC + LOG" if with_music else "SILENCE + LOG"
        print(f"\n  Condition: {label}  →  saving to {csv_path}")

    print()
    print("  ┌──────────────────────────────────────────────────┐")
    print("  │           RHYTHMIC SCAFFOLD  v1.0               │")
    print("  │       SID prototype — coding rhythm coach        │")
    print("  └──────────────────────────────────────────────────┘")
    print()
    print("  The groove runs slightly AHEAD of your typing tempo.")
    print("  You'll unconsciously speed up to match it — that's the scaffold.")
    print()
    print("  Regular typing  →  sharp groove  (you're in flow)")
    print("  Erratic typing  →  groove dissolves  (you're searching)")
    print("  Stuck too long  →  groove goes off-beat  (take a break)")
    print()
    print("  Start typing in your editor.  Ctrl+C to stop.\n")
    print("  " + "─" * 78)
    print(
        f"  {'TIME':>5}  {'STATE':<8}  "
        f"{'USER BPM':>8}  {'GROOVE BPM':>10}  "
        f"{'ACTIVITY':<14}  {'JITTER':<14}"
    )
    print("  " + "─" * 78)

    signal.signal(signal.SIGINT, signal_handler)

    tracker = ActivityTracker(
        window_duration=config.ACTIVITY_WINDOW_SECONDS,
        stuck_threshold=config.STUCK_THRESHOLD,
        stuck_duration =config.STUCK_DURATION_SECONDS,
    )
    engine = SonicEngine(
        sample_rate  =config.SAMPLE_RATE,
        block_size   =config.BLOCK_SIZE,
        master_volume=config.MASTER_VOLUME if with_music else 0.0,
    )

    try:
        tracker.start()
        engine.start(tracker)

        start      = time.time()
        last_print = 0.0

        while (time.time() - start) < config.SESSION_DURATION_SECONDS:
            now = time.time()

            if (now - last_print) >= 1.0:
                elapsed  = now - start
                activity = tracker.get_activity_score()
                jitter   = tracker.get_jitter()
                fatigue  = tracker.get_fatigue()
                stuck    = tracker.get_stuck_state()
                user_bpm = tracker.get_current_bpm()
                groove   = tracker.get_paced_bpm()
                lead     = groove - user_bpm

                if stuck:
                    state = "STUCK"
                elif fatigue > 0.65:
                    state = "TIRED"
                elif jitter > 0.68 and activity > 0.12:
                    state = "SEARCH"
                elif activity < 0.18:
                    state = "IDLE"
                elif jitter < 0.32 and user_bpm > 95 and activity > 0.38:
                    state = "FLOW"
                else:
                    state = "FOCUS"

                mm = int(elapsed) // 60
                ss = int(elapsed) %  60

                fatigue_bar = _bar(fatigue)
                print(
                    f"  {mm:02d}:{ss:02d}  {state:<8}  "
                    f"{user_bpm:>7.1f}   {groove:>8.1f} (+{lead:.1f})  "
                    f"[{_bar(activity)}] {activity:.2f}  "
                    f"[{_bar(jitter)}] {jitter:.2f}  "
                    f"[{fatigue_bar}] {fatigue:.2f}"
                )

                if csv_writer:
                    csv_writer.writerow([
                        round(elapsed, 1), state,
                        round(activity, 4), round(jitter, 4), round(fatigue, 4),
                        round(user_bpm, 2), round(groove, 2), int(stuck)
                    ])
                    csv_file.flush()

                last_print = now

            time.sleep(0.1)

        print("\n  ✓ Session complete.")
        if csv_file:
            print(f"  ✓ Metrics saved to: {sys.argv[2]}")
            csv_file.close()
        engine.request_stop()

    except Exception as e:
        print(f"\nError: {e}")
        import traceback; traceback.print_exc()
    finally:
        try: tracker.stop()
        except Exception: pass
        try: engine.request_stop()
        except Exception: pass
        if csv_file:
            try: csv_file.close()
            except Exception: pass


if __name__ == "__main__":
    main()
