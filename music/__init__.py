"""Music intelligence for the existing xmas-led controller.

Assumptions, so the lighting process stays the single authority:

- ``web_ui.artnet_loop`` remains the only Art-Net sender. This package never
  opens a DMX socket, never schedules the sun, and never replaces ``/api/state``.
- Expensive transcription (Essentia, madmom, Demucs, Whisper) stays in the
  separate music repository. Runtime code here is the stdlib. Song-analysis
  ``foundation.json`` is adapted when it exists; a local WAV pass covers the
  offline slice when those environments are not installed.
- Analysis documents are version 1 and may be partial. Missing sections, chords,
  or drums are omitted rather than invented as facts. The compiler then uses a
  single phrase, or energy labels when the local analyzer measured them.
- Section clips use the existing arrangement. They respect the one-second
  server minimum. Beat-level motion is an ``events`` accent list, evaluated
  while rendering, and is not a clip per beat. A matched MIDI score also keeps
  a ``notes`` list (melody, bass, kick, snare). The render loop paints those
  onto the frame after the section effect. The timeline editor's five-second
  resize floor is unchanged. Notes stay off the public API snapshot.
- ``clip.speed`` multiplies the speed fader. ``clip.color`` overrides that
  port's tint only while the clip is active.
- Effect phase follows the external musical clock only when
  ``arrangement.clock.source`` is ``external``. Manual effects and ordinary
  arrangement playback keep the process clock, so existing shows do not jump.
- Pair modes are placed on both lanes. Their ``port_idx`` behavior is what
  makes the two helices read as one display.
- The compiler does not select ``alternate`` or any flashing emergency pattern.
  Accents are at least 50 ms and are rejected when they bunch tighter than
  120 ms. Compiled colors stay at or below 200 per channel.
- Particle modes (snow, meteor, sparkle) are not used for shows because they
  carry scratch state. A backward musical seek still clears that scratch.
- Autonomous direction is off until a show is activated. A palette click,
  blackout, or explicit manual action pauses the timeline and holds autonomy.
  Solar, streaming, and blackout gating in ``web_ui`` are unchanged and win.
- An internet stream is not assumed to match terrestrial FM. Stream URLs are
  stored and can be decoded later; unit tests do not open the network.
- File follow publishes position from samples read, on a side thread. The
  render loop only reads the latest snapshot.

The first application is 105.3 The Breeze, once a recording has been prepared.
"""

ANALYSIS_VERSION = 1
COMPILER_VERSION = "section-clips-v1"
