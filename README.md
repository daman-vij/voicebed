# voicebed

[![tests](https://github.com/daman-vij/voicebed/actions/workflows/test.yml/badge.svg)](https://github.com/daman-vij/voicebed/actions/workflows/test.yml)

Put music under a talking video with one command. voicebed lowers the music when someone speaks, brings it back in the pauses, and masters the result to -14 LUFS for YouTube. The picture is copied, not re-encoded.

```
python voicebed.py talk.mp4 music.mp3 out.mp4
```

```
voice +0.0 dB, music -10.8 dB, mix +2.0 dB
finished file: -14.4 LUFS, true peak -1.3 dBFS
```

That output is from a real 27-second Hindi talking clip. It took about 8 seconds on my PC.

## Install

You need Python 3.9 or newer and [FFmpeg](https://ffmpeg.org/download.html) on your PATH. There is nothing to `pip install`. Download `voicebed.py` and run it.

## Common changes

| I want | Add |
| --- | --- |
| Quieter music in the pauses | `--bed -28` (default is about -24 LUFS) |
| Music to drop more under speech | `--duck-ratio 12` (default 8) |
| To start 30 seconds into the song | `--offset 30` |
| A longer ending fade | `--fade-out 8` (default 4 seconds) |
| Short music to stop, not repeat | `--no-loop` |
| Sound only, no video | name the output `out.wav` or `out.mp3` |

Run `python voicebed.py --help` for every option.

## How it works

1. **Measure.** FFmpeg measures the loudness of the voice and the music. Each gets one fixed gain, so the volume does not pump up and down.
2. **Make room.** The music loses its rumble, and dips a little around 320 Hz and 2.5 kHz, where speech needs to be clear.
3. **Duck.** The voice controls a compressor on the music. It drops quickly when speech starts and returns over about a second.
4. **Master.** The mix is moved to -14 LUFS, then a limiter catches the peaks. voicebed measures the finished file and prints the result.

## Limits

- One voice track and one music track. It does not remove noise or fix a bad recording.
- The final loudness is usually within 1 LU of the target. A very peaky voice can land lower.
- In a video with long pauses, the music can sit 2 to 3 dB above the `--bed` value.
- You need the rights to the music you use.

## Tests

```
python -m unittest discover -s tests
```

The tests make their own audio with FFmpeg, then check loudness, ducking, sync, picture copy and error messages.

## License

[MIT](LICENSE)
