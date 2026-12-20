"""Shared constants. No third-party imports here (must stay import-safe)."""

APP_NAME = "MiniEQ"
APP_ID = "minieq"
VERSION = "1.0.0"

# ---- audio format -------------------------------------------------------
RATE = 48000
CHANNELS = 2
BLOCK = 480                  # frames per processing block  -> 10 ms
LATENCY_MS = 5               # requested pulse/pipewire latency for fallback tools
SINK_NAME = "MiniEQ"

# ---- bounded sound-server stream buffers (bytes, float32 stereo @ 48 kHz) --
# 1 ms = 384 bytes.  The pump uses libpulse-simple directly with these tiny
# server-side limits instead of multi-megabyte default buffers and pipes.
# Keeping maxlength small is what prevents temporary stalls from turning into
# a permanent seconds-long audio backlog.  prebuf must stay > 0: with 0,
# PipeWire-Pulse does not resume playback after an underrun.
STREAM_MAXLENGTH = 8192      # ~21 ms hard cap per direction
STREAM_TLENGTH = 4096        # playback target (~11-16 ms after server clamp)
STREAM_PREBUF = 1024         # ~2.7 ms start/resume threshold (>0!)
STREAM_MINREQ = 2048         # ~5.3 ms playback request unit
STREAM_FRAGSIZE = 2048       # ~5.3 ms capture fragment

# ---- limiter ------------------------------------------------------------
# Lookahead peak limiter (no waveshaping):
#   * forward minimum of the required gain over LIM_W+1 frames
#   * K-sample causal moving average = smooth attack/release ramp
#   * total pipeline latency = LIM_W + LIM_K - 1 = LOOKAHEAD frames
LIM_W = 24                   # 0.5 ms forward peak window
LIM_K = 25                   # 0.5 ms gain ramp smoothing
LOOKAHEAD = LIM_W + LIM_K - 1   # 48 frames = 1 ms total limiter delay
CEILING = 0.977              # -0.2 dBFS output ceiling

# ---- equalizer ----------------------------------------------------------
BAND_FREQS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
BAND_LABELS = ("31", "62", "125", "250", "500", "1K", "2K", "4K", "8K", "16K")
BAND_Q = 1.41
BAND_RANGE_DB = 12.0         # slider 0..100  ->  -12 .. +12 dB
NBANDS = len(BAND_FREQS)

# ---- layers (approximate real-time source separation) -------------------
LAYER_NAMES = ("VOX", "DRM", "BASS", "INST")
LAYER_FULL = ("Vocals", "Drums", "Bass", "Instruments")
LAYER_MIN = 0
LAYER_MAX = 200              # 200 % = +6 dB for that layer
LAYER_UNITY = 100

# ---- concert hall -------------------------------------------------------
HALL_DEFAULT_PCT = 35        # reverb amount when concert hall is enabled (0..100)
HALL_FADE = 0.20             # per-block wet-mix smoothing (about 50 ms)

# ---- volume / boost -----------------------------------------------------
# Boost = transparent loudness maximiser:
#   * above 100 % the volume knob adds up to +4 dB of clean make-up on top of
#     the linear gain, so 200 % is a total of +10 dB (2x perceived loudness);
#   * on material that already peaks at full scale the lookahead limiter would
#     eat most of that gain, so a slow level detector adds up to +8 dB of
#     extra drive into the limiter (still a pure gain envelope - no waveshaper);
#   * quiet material keeps the full +10 dB with no limiting at all.
# Nothing here touches the waveform: no tanh, no clipping, no waveshaping.
VOL_MIN = 0
VOL_MAX = 200                # 200 % = "+2x" loudness (≈ +10 dB)
VOL_UNITY = 100

BOOST_EXTRA_DB = 4.0         # clean make-up on top of volume at 200 %
BOOST_DRIVE_DB = 8.0         # extra limiter drive for hot, full-scale material
BOOST_LEVEL_MS = 400.0       # slow RMS detector for the drive decision
BOOST_CLEAN_RMS_DB = -4.5    # desired output RMS where extra drive starts
BOOST_DRIVE_RANGE_DB = 2.0   # dB over that point to reach full drive

PRESETS = {
    "Flat":  [50, 50, 50, 50, 50, 50, 50, 50, 50, 50],
    "Bass":  [82, 76, 68, 58, 50, 48, 50, 52, 55, 55],
    "Vocal": [40, 42, 48, 58, 68, 72, 68, 60, 52, 48],
    "Rock":  [72, 66, 58, 50, 46, 50, 58, 66, 70, 68],
    "Night": [62, 58, 54, 52, 56, 60, 58, 52, 46, 42],
}

# ---- theme --------------------------------------------------------------
BG = "#14161a"
PANEL = "#1c1f26"
TROUGH = "#2b303a"
FG = "#e8eaed"
MUTED = "#8b929e"
ACCENT = "#4cc2ff"
WARN = "#ffb454"
DANGER = "#ff5f56"

FONT_S = ("DejaVu Sans", 8)
FONT_XS = ("DejaVu Sans", 7)
FONT_TITLE = ("DejaVu Sans", 11, "bold")

METER_W = 140
METER_H = 8
