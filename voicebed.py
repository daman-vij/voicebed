#!/usr/bin/env python3
"""voicebed: put music under a talking video, duck it when someone speaks, and master for YouTube.

    python voicebed.py talk.mp4 music.mp3 out.mp4

Needs only Python 3.9+ and FFmpeg. The picture is copied, never re-encoded.
"""
import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VOICE_LUFS = -16.0  # working level of the voice before the final gain
FORMAT = "aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo"


class VoicebedError(Exception):
    """A problem the user can fix, shown without a traceback."""


def run(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise VoicebedError(f"{cmd[0]} was not found. Install FFmpeg and make sure it is on your PATH.") from None
    if p.returncode:
        raise VoicebedError(f"{cmd[0]} failed:\n{p.stderr.strip()[-1200:]}")
    return p


def probe(path):
    """Return (duration in seconds, has a real video stream). Fails if there is no audio."""
    if not Path(path).is_file():
        raise VoicebedError(f"File not found: {path}")
    out = run(["ffprobe", "-v", "error", "-show_entries",
               "format=duration:stream=codec_type:stream_disposition=attached_pic", "-of", "json", str(path)]).stdout
    info = json.loads(out)
    streams = info.get("streams", [])
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise VoicebedError(f"No audio track in {path}")
    video = any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams)
    return float(info["format"]["duration"]), video


def read_loudness(log):
    """Pull integrated LUFS and true peak out of an ebur128 log."""
    loud = re.findall(r"\bI:\s+(-?[\d.]+|-inf|nan) LUFS", log)
    peak = re.findall(r"Peak:\s+(-?[\d.]+|-inf|nan) dBFS", log)
    if not loud:
        raise VoicebedError("FFmpeg gave no loudness reading")
    return float(loud[-1]), float(peak[-1]) if peak else float("nan")


def measure(inputs, graph):
    """Loudness of the [out] pad of a filter graph."""
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-nostdin", *inputs, "-filter_complex",
             f"{graph};[out]ebur128=peak=true[m]", "-map", "[m]", "-f", "null", "-"])
    return read_loudness(p.stderr)


def audible(lufs, what):
    if not lufs > -69:  # also catches nan
        raise VoicebedError(f"The {what} is silent, so there is nothing to level")
    return lufs


AUDIO_ONLY = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus"}


def codec_for(path):
    return {".wav": ["-c:a", "pcm_s16le"], ".flac": ["-c:a", "flac"],
            ".mp3": ["-c:a", "libmp3lame", "-b:a", "256k"], ".ogg": ["-c:a", "libvorbis", "-q:a", "7"],
            ".opus": ["-c:a", "libopus", "-b:a", "192k"]}.get(Path(path).suffix.lower(), ["-c:a", "aac", "-b:a", "256k"])


def mix(video, music, out, bed=-24.0, target=-14.0, peak=-1.5, offset=0.0, fade_in=1.5, fade_out=4.0,
        duck_threshold=0.015, duck_ratio=8.0, loop=True, overwrite=False):
    """Write `out` and return a dict of the gains used and the levels measured in the finished file."""
    out = Path(out)
    if out.resolve() in (Path(video).resolve(), Path(music).resolve()):
        raise VoicebedError("The output must be a new file, not one of the inputs")
    existed = out.exists()
    if existed and not overwrite:
        raise VoicebedError(f"{out} already exists. Add --overwrite to replace it.")
    length, has_video = probe(video)
    has_video = has_video and out.suffix.lower() not in AUDIO_ONLY
    music_length, _ = probe(music)
    if not 0 <= offset < music_length:
        raise VoicebedError(f"--offset must be between 0 and the music length ({music_length:.1f} s)")

    inputs = ["-i", str(video), *(["-stream_loop", "-1"] if loop else []), "-i", str(music)]
    # The voice is padded to the full length, so music carries on if the talking stops early.
    voice = f"[0:a:0]{FORMAT},apad,atrim=0:{length:.3f}"
    fade_out = min(fade_out, length)
    fades = (f",afade=t=in:d={fade_in}" if fade_in > 0 else "") + (
        f",afade=t=out:st={length - fade_out:.3f}:d={fade_out:.3f}" if fade_out > 0 else "")
    # Cut rumble, then dip the low mids and 2.5 kHz, where speech needs the room.
    bed_chain = (f"[1:a:0]{FORMAT},atrim={offset}:{offset + length:.3f},asetpts=PTS-STARTPTS,highpass=f=35,"
                 f"equalizer=f=320:t=q:w=1:g=-1.5,equalizer=f=2500:t=q:w=1.4:g=-4.5{fades},"
                 f"apad,atrim=0:{length:.3f}")

    with ThreadPoolExecutor(2) as pool:
        v = pool.submit(measure, inputs[:2], f"{voice}[out]")
        m = pool.submit(measure, inputs, f"{bed_chain}[out]")
        voice_gain = VOICE_LUFS - audible(v.result()[0], "voice")
        # `bed` is given at the final loudness, so take off the gain the whole mix gets later.
        music_gain = bed - (target - VOICE_LUFS) - audible(m.result()[0], "music")

    graph = (f"{voice},volume={voice_gain:.2f}dB,asplit=2[v][key];{bed_chain},volume={music_gain:.2f}dB[m];"
             f"[m][key]sidechaincompress=threshold={duck_threshold}:ratio={duck_ratio}:attack=35:release=900:knee=8[d];"
             "[v][d]amix=inputs=2:normalize=0:duration=first")
    mix_gain = target - audible(measure(inputs, f"{graph}[out]")[0], "mix")

    limit = 10 ** (peak / 20)
    try:
        run(["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-y", *inputs, "-filter_complex",
             f"{graph},volume={mix_gain:.2f}dB,alimiter=limit={limit:.4f}:attack=3:release=60:level=disabled[a]",
             *(["-map", "0:v:0", "-c:v", "copy"] if has_video else []), "-map", "[a]", *codec_for(out),
             "-ar", "48000", str(out)])
    except VoicebedError:
        if not existed:
            out.unlink(missing_ok=True)  # do not leave a broken file behind
        raise
    lufs, true_peak = measure(["-i", str(out)], "[0:a:0]anull[out]")
    return {"voice_gain_db": round(voice_gain, 1), "music_gain_db": round(music_gain, 1),
            "mix_gain_db": round(mix_gain, 1), "lufs": lufs, "true_peak_dbfs": true_peak}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Put ducked music under a talking video and master it for YouTube.")
    ap.add_argument("video", help="video or audio file with the voice")
    ap.add_argument("music", help="music file")
    ap.add_argument("out", help="new file to write: a video, or audio only (.wav, .mp3, .m4a, .flac)")
    ap.add_argument("--bed", type=float, default=-24.0, help="music loudness in LUFS when nobody speaks (default -24)")
    ap.add_argument("--target", type=float, default=-14.0, help="loudness of the finished file in LUFS (default -14)")
    ap.add_argument("--peak", type=float, default=-1.5, help="limiter ceiling in dBFS (default -1.5)")
    ap.add_argument("--offset", type=float, default=0.0, help="start this many seconds into the music")
    ap.add_argument("--fade-in", type=float, default=1.5)
    ap.add_argument("--fade-out", type=float, default=4.0)
    ap.add_argument("--duck-threshold", type=float, default=0.015, help="voice level that starts the ducking")
    ap.add_argument("--duck-ratio", type=float, default=8.0, help="higher = music drops more under speech")
    ap.add_argument("--no-loop", dest="loop", action="store_false", help="let short music end instead of repeating")
    ap.add_argument("--overwrite", action="store_true", help="replace the output file if it exists")
    try:
        r = mix(**vars(ap.parse_args(argv)))
    except VoicebedError as e:
        print(f"voicebed: {e}", file=sys.stderr)
        return 1
    print(f"voice {r['voice_gain_db']:+.1f} dB, music {r['music_gain_db']:+.1f} dB, mix {r['mix_gain_db']:+.1f} dB")
    print(f"finished file: {r['lufs']:.1f} LUFS, true peak {r['true_peak_dbfs']:.1f} dBFS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
