# From raw signal to pedal value

A guided tour of the processing chain as it stands today. Every figure here
comes from **synthetic data** (`python tools/walkthrough.py --out docs/walkthrough`).
The synthetic model is described in `emgproc/synthetic.py`: band-limited muscle
noise, a made-up crosstalk matrix, mains hum, drift and electrode offset. It
shows how the code behaves, not how real faces behave. Run the same script on
a real recording later (`python tools/walkthrough.py data/<stem>`) and compare.

## What exists and what doesn't

| Stage | Status | Where |
|---|---|---|
| 1. Acquisition: ADS1298, 3 ch, 4 kSPS, 24-bit, over USB | **Works on the board** | firmware `revA_bringup`, `emgproc/stream.py` |
| 2. Band-pass 20–450 Hz + mains notches | **Built**, causal | `emgproc/filters.py` `Preprocess` |
| 3. Envelope (effort): rect+LP, moving RMS, TKEO | **Built**, causal, compared in reports | `filters.py`, `evaluate.py` §3 |
| 4. Channel separation / crosstalk | **Measured only.** Nothing unmixes yet (no ICA/NMF); the classifier uses the channel pattern | `evaluate.py` §2 |
| 5. Windowed features | **Built** | `emgproc/features.py` |
| 6. Gesture classifier (shrinkage LDA) | **Built, offline only.** Trained and tested on recorded sessions; not running live yet | `evaluate.py` §4 |
| 7. Gesture + envelope → pedal parameter | **Prototype, offline only.** Mapping not decided, nothing tuned | `emgproc/pedal.py`, `walkthrough.py` |
| Live 0–1 value per *channel* | **Built** (no classifier in the loop) | `tools/live_envelope.py` |
| Movement reconstruction (continuous estimate of what each muscle is doing, e.g. brow height) | **Not started** | – |
| Sending values to the pedal unit | **Not started** (no wireless in the bring-up firmware) | – |

## 1. Raw samples

![raw](docs/walkthrough/01_raw.png)

The ADS1298 measures each electrode pair as a voltage difference, 4000 times a
second, at gain 6 (±400 mV range, 0.048 µV per step). Electrode DC offsets
(tens of mV) and slow drift are far larger than the muscle signal, which
looks like fuzz on top. The spectrum shows a broad muscle hump between about
20 and 300 Hz and sharp mains lines at 60, 120, 180 Hz and so on.

## 2. Filtering

![filtered](docs/walkthrough/02_filtered.png)

A 4th-order Butterworth band-pass (20–450 Hz) keeps the band where surface
EMG lives. It throws away DC, drift, cable and head movement and eye movements
(all below 20 Hz) and noise above 450 Hz. Notches remove the mains lines.
Everything is causal: each output sample depends only on past input, so the
same code can run live. What's left at rest is amplifier noise, about 1 µVrms
on the real board with the inputs shorted.

## 3. Envelope: from oscillation to effort

![envelope](docs/walkthrough/03_envelope.png)

EMG is the summed firing of many motor units: a zero-mean, noise-like
oscillation whose *size* grows with effort. Rectifying (absolute value) and
smoothing gives the **envelope**, a slow signal that tracks effort. There are
three variants:

- **rect + low-pass** (3, 5 or 10 Hz): the classic linear envelope.
- **moving RMS** (50 or 150 ms): the same idea, with a boxcar window.
- **TKEO + low-pass**: the Teager-Kaiser operator emphasises the sharp onsets of
  motor-unit bursts, giving a cleaner rest baseline and earlier detection in
  noise.

The knob is **delay against steadiness**: more smoothing means a steadier
pedal value but a later response. `evaluate_session.py` §3 measures both for
each method: delay after the true onset (cue reaction time removed), ripple,
and whether light < medium < strong stays in order. The envelope is the
signal that a *continuous* pedal control (sweep, depth, drive) would follow.

## 4. Channels and crosstalk ("isolation")

![channels](docs/walkthrough/04_channels.png)

Each electrode pair picks up every nearby muscle, so a brow raise shows on
CH1 (frontalis) and also partly on CH2 and CH3. Because each gesture lights
the channels in its *own proportions*, gestures form separate clouds in
channel space even with heavy crosstalk. Today the system **measures** this
(the crosstalk matrix in §2 of the report) and **relies on** it in the
classifier. It does not unmix the channels. Unmixing, such as ICA or
non-negative matrix factorisation on the envelopes, is a candidate next step
if real crosstalk turns out worse than the classifier can handle.

## 5. Features

![features](docs/walkthrough/05_features.png)

Every 50 ms, the last 200 ms of each channel is reduced to a few numbers:
RMS, mean absolute value, waveform length, zero crossings, slope sign changes
(the "Hudgins set"), log-variance, and mean and median frequency. With 3
channels and 8 features, that's 24 numbers per window. Log-variance is just
RMS on a log scale, but it makes "same gesture, different effort" look
alike, which helps the classifier.

## 6. Gesture classifier

![classifier](docs/walkthrough/06_classifier.png)

**Linear discriminant analysis** treats each class (rest, brow, frown, jaw)
as a cloud in feature space with a shared shape, and assigns each window to
the most likely cloud. It's the standard EMG baseline: it trains in
milliseconds, needs little data, and is cheap enough for a microcontroller.
"Shrinkage" keeps it stable with few examples. The report trains it on all
repetitions but one and tests on the one left out, so the score reflects
unseen data. Most errors fall at gesture edges, where a window straddles rest
and activity. On real data, the key test is a *second session* (band taken
off and put back on), because electrode position shifts between sessions.

## 7. Pedal value (prototype)

![pedal](docs/walkthrough/07_pedal.png)

`emgproc/pedal.py` sketches one way to combine the two control signals:

1. The **classifier picks which gesture is in control**. It has to win 3
   windows in a row (150 ms) to take over, so one bad window can't move the pedal.
2. That gesture's **parameter follows its envelope** on its best channel,
   scaled 0–1 between the rest level and full effort.
3. **Attack and release smoothing** (80 ms up, 400 ms down) keeps the effect
   from jumping.

So, for example, brow could sweep a filter, frown could set drive, and jaw
could be a third control, each with its own intensity. None of this is decided
or tuned. It exists so the whole chain can be seen end to end.

## Run it yourself, no hardware needed

```sh
cd emg_headband/processing
python tools/walkthrough.py                          # these figures, plus explanations printed per stage
python tools/live_envelope.py --sim                  # hold 1 / 2 / 3 in the window: brow / frown / jaw
python tools/live_envelope.py --sim --auto           # the simulated wearer gestures on their own
python tools/record_gestures.py --sim --name test    # the real recorder, with a simulated wearer following the cues
python tools/evaluate_session.py data/SIM_<...>_test # the report for that recording
```

Synthetic files are named `SIM_...`, carry `"synthetic": true`, and every
report and figure made from them says SYNTHETIC.
