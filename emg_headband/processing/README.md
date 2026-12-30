# EMG processing tests (Rev A headband)

Tools for recording labelled facial EMG from the Rev A board and comparing
ways to turn it into pedal control. Everything runs on the Mac from the
bring-up firmware's raw 4 kSPS stream (`bin` mode), and every filter is causal,
so the numbers are what a live pedal would get.

```
emgproc/            library
  stream.py           raw serial stream from the board (background reader)
  session.py          session files: <stem>.npz (µV) + <stem>.json (labels, metadata)
  protocol.py         the cue sequence (gestures x effort levels x reps, shuffled)
  filters.py          20-450 Hz band-pass + mains notches; envelopes: rect+LP, moving RMS, TKEO
  features.py         windowed features: RMS, MAV, WL, ZC, SSC, log-var, mean/median freq
  evaluate.py         quality, activation/crosstalk, envelope delay/ripple/level order, LDA
  report.py           report.md + figures
  synthetic.py        SYNTHETIC sessions for testing the code (marked synthetic everywhere)
  simsource.py        SYNTHETIC real-time board (same interface as stream.py) for --sim
  pedal.py            PROTOTYPE: gesture + envelope -> 0-1 pedal parameter values
tools/
  record_gestures.py  guided, labelled recording
  evaluate_session.py report for a session (or --synthetic)
  live_envelope.py    live EMG + envelope + a 0-1 "pedal" value per channel
  walkthrough.py      one figure per stage, raw -> pedal value (see PIPELINE.md)
docs/walkthrough/     those figures, from synthetic data
tests/                pytest on synthetic data
```

The firmware's own filtered plot (no processing here) is
`../firmware/revA_bringup/tools/revA_live.py`.

## Setup

```sh
cd emg_headband/processing
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m pytest tests            # 8 tests, synthetic data
```

Only one program can hold the board's serial port: close any monitor, plotter
or the Arduino IDE first.

## Pipeline lab (browser)

`lab/index.html` is an interactive page with the same chain written in JavaScript:
synthetic source, filters, envelopes, features, LDA and the pedal mapper. Pick a
stage, move its settings and watch the scope, metrics, classifier and pedal
knobs change. It has a live mode driven by keys 1/2/3 and loads a
`revA_host.py` CSV. Open the file in a browser; it needs no server. The Python
package remains the reference implementation.

## Try it without hardware

Every tool runs against a simulated board with `--sim`. A simulated wearer
follows the recorder's cues, or your key presses in the live view. Files
are named `SIM_...` and marked synthetic. **[PIPELINE.md](PIPELINE.md)** walks
through each processing stage with figures, and says which stages exist and
which are only planned.

```sh
python tools/walkthrough.py                          # figures + explanation per stage
python tools/live_envelope.py --sim                  # hold 1/2/3 = brow/frown/jaw, q/w/e = effort
python tools/record_gestures.py --sim --name test    # full recorder, simulated wearer
python tools/evaluate_session.py data/SIM_<...>_test
```

## Safety

With electrodes on skin while USB is connected: the laptop runs on its own
battery with the charger unplugged, and no guitar, amp or pedal is connected.
The recorder asks before it starts.

## What to record

Prep the skin (alcohol wipe, let it dry), gel electrodes or the flex with gel.
Record the placement in `--placement` every time.

1. **Contact check** (no file):
   `python tools/record_gestures.py --check`. Aim for a few µVrms of rest
   noise per channel and no lead-off OFF flags.
2. **Forearm first**, the easy, big signal, through the TRS jack (CH1 only):
   tip = + and ring = − 2-3 cm apart along the forearm flexors, sleeve = REF on the
   bony elbow.
   `python tools/record_gestures.py --name forearm --gestures fist --reps 5 --placement "TRS: forearm flexors, REF elbow"`
3. **Forehead with the flex** (CH1-3; unplug the TRS cable, they share CH1):
   `python tools/record_gestures.py --name forehead --placement "flex: CH1 R frontalis, CH2 corrugator, CH3 temporalis, REF midline"`
   That is 27 cues (brow raise, frown, jaw clench at light/medium/strong,
   3 reps) in about 2.5 minutes.
4. **Repeat the forehead session** after taking the band off and on, and on another
   day if you can. How well a model trained on one session works on another is
   the real test for a wearable.

Then: `python tools/evaluate_session.py data/<stem>`, which writes
`reports/<stem>/report.md` and figures.

## What the report tells you

1. **Quality.** Rest noise in the EMG band, mains line height, DC offset,
   clipping, lead-off. Floating inputs (nothing connected) show hundreds of mV
   of offset and clipping. That is expected and means nothing.
2. **Activation and crosstalk.** Per gesture, how many dB each channel rises
   above rest. This shows which gestures are separable on which channels with
   this electrode layout.
3. **Envelopes (continuous control).** For each causal envelope: delay
   behind the true muscle onset (cue reaction time removed), ripple at rest and
   while holding, and whether it orders light < medium < strong. The pedal
   trade-off is delay against steadiness.
4. **Gestures (discrete control).** Shrinkage LDA on 200 ms windows, rest
   included, cross-validated by repetition, for several feature sets, with a
   confusion matrix.

Synthetic reports carry a SYNTHETIC banner. Their numbers only prove that the code runs.

## Live

`python tools/live_envelope.py [--method rect|rms|tkeo] [--full 200]`: stay
relaxed for the first 3 s while it calibrates rest, then each channel shows a
0-1 value between rest and `--full` µV. This is the shape of the signal a
pedal parameter would follow.
