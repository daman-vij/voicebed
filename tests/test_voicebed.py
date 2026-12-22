"""End-to-end tests on audio made by FFmpeg itself, so no media files are needed."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voicebed  # noqa: E402


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def level(path, start, length, freq):
    """Mean level (dB) of a narrow band, used to hear the music on its own."""
    log = subprocess.run(["ffmpeg", "-nostats", "-nostdin", "-ss", str(start), "-t", str(length), "-i", str(path), "-af",
                          f"bandpass=f={freq}:t=q:w=20,bandpass=f={freq}:t=q:w=20,volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(re.search(r"mean_volume: (-?[\d.]+) dB", log).group(1))


class VoicebedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.talk, cls.music = cls.dir / "talk.mp4", cls.dir / "music.wav"
        # "Speech": noise above 1.5 kHz, talking from 4-10 s and 14-20 s. Music: a 440 Hz tone, only 7 s long.
        ff("-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=20", "-f", "lavfi", "-i",
           "anoisesrc=d=20:c=pink:a=0.3:seed=1,highpass=f=1500,highpass=f=1500,"
           "volume='if(between(t,4,10)+between(t,14,20),1,0)':eval=frame",
           "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", cls.talk)
        ff("-f", "lavfi", "-i", "sine=f=440:d=7", cls.music)
        cls.out = cls.dir / "out.mp4"
        cls.report = voicebed.mix(cls.talk, cls.music, cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_loudness_and_peak(self):
        self.assertAlmostEqual(self.report["lufs"], -14, delta=1)
        self.assertLess(self.report["true_peak_dbfs"], -0.5)

    def test_music_ducks_under_speech_and_comes_back(self):
        gap, speech, gap2 = (level(self.out, s, 2, 440) for s in (2, 6, 12))
        self.assertGreater(gap - speech, 4)
        self.assertGreater(gap2 - speech, 2)

    def test_picture_is_copied_and_length_kept(self):
        def md5(p):
            return subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-map", "0:v", "-c", "copy", "-f", "md5", "-"],
                                  capture_output=True, text=True, check=True).stdout
        self.assertEqual(md5(self.talk), md5(self.out))
        self.assertAlmostEqual(voicebed.probe(self.out)[0], 20, delta=0.15)

    def test_no_loop_lets_short_music_end(self):
        out = self.dir / "noloop.wav"
        voicebed.mix(self.talk, self.music, out, loop=False)
        self.assertLess(level(out, 11.5, 2, 440), level(self.out, 11.5, 2, 440) - 20)

    def test_late_audio_stays_in_sync(self):
        late, out = self.dir / "late.mp4", self.dir / "late_out.wav"
        ff("-i", self.talk, "-itsoffset", "2", "-i", self.talk, "-map", "0:v", "-map", "1:a", "-c", "copy", late)
        voicebed.mix(late, self.music, out)
        self.assertLess(level(out, 4.3, 1.4, 3000), level(out, 6.5, 1.4, 3000) - 20)

    def test_clear_errors(self):
        silent, mute = self.dir / "silent.wav", self.dir / "mute.mp4"
        ff("-f", "lavfi", "-i", "anullsrc=d=3", silent)
        ff("-i", self.talk, "-an", "-c", "copy", mute)
        new = self.dir / "new.mp4"
        cases = [((self.talk, silent, new), "silent"), ((silent, self.music, new), "silent"),
                 ((mute, self.music, new), "No audio"), ((self.dir / "nope.mp4", self.music, new), "not found"),
                 ((self.talk, self.music, self.out), "already exists"), ((self.talk, self.music, self.talk), "new file")]
        for args, text in cases:
            with self.subTest(text=text), self.assertRaisesRegex(voicebed.VoicebedError, text):
                voicebed.mix(*args)
        self.assertFalse(new.exists())


if __name__ == "__main__":
    unittest.main()
