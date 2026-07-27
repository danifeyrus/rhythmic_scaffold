# Rhythmic Scaffold

Rhythmic Scaffold is a research prototype that adapts an audio groove to a
user's typing rhythm. It estimates activity, tempo, timing irregularity and
fatigue from keyboard events, then changes the audio layers in real time.

The repository contains the prototype, anonymized experimental results and a
script for comparing music and silence sessions.

## Requirements

- Python 3.10 or newer
- An audio output device
- Windows, macOS or Linux

## Installation

```bash
python -m venv .venv
```

Activate the environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

On macOS or Linux:

```bash
source .venv/bin/activate
```

Install the dependencies:

```bash
python -m pip install -r requirements.txt
```

## Usage

Run a regular 25-minute session:

```bash
python main.py
```

Run a music session and save metrics:

```bash
python main.py save results/P01_music.csv
```

Run a silent session and save metrics:

```bash
python main.py silence results/P01_silence.csv
```

Compare two recorded sessions:

```bash
python compare.py results/P01_music.csv results/P01_silence.csv
```

## Repository structure

```text
.
├── activity_tracker.py
├── compare.py
├── config.py
├── main.py
├── sonic_engine.py
├── requirements.txt
├── results/
└── sounds/
```

`config.py` contains the session, tempo, activity and audio parameters.
`results/` contains anonymized CSV measurements. `sounds/` contains the WAV
loops required by the audio engine.

## Data format

Each recorded row contains elapsed time, inferred state, activity, jitter,
fatigue, user BPM, groove BPM and the stuck-state flag. Participant identifiers
in the bundled results are pseudonymous.

## Privacy

The prototype records event timing only. It does not store pressed keys or
typed text.
