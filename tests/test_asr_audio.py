"""Exercise real local audio conversion before the supported ASR array entry."""
from types import SimpleNamespace
import wave

import numpy as np

from reno import asr, media


def write_pcm(path, samples, *, channels, rate):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.astype("<i2").tobytes())


def test_decode_audio_normalizes_little_endian_pcm(tmp_path):
    wav = tmp_path / "mono.wav"
    samples = np.array([-32768, -16384, 0, 16384, 32767], dtype=np.int16)
    write_pcm(wav, samples, channels=1, rate=16000)

    decoded = media.decode_audio(wav)

    assert decoded.dtype == np.float32
    np.testing.assert_array_equal(decoded, samples.astype(np.float32) / np.float32(32768))


def test_asr_transcribes_resampled_array_and_preserves_segment_writes(tmp_path, monkeypatch):
    video_id = "sample"
    wav = tmp_path / video_id / "audio16k.wav"
    wav.parent.mkdir()
    samples = np.empty((800, 2), dtype=np.int16)
    samples[:400] = -16384
    samples[400:] = 8192
    # A previously generated audio file can bear the canonical name while still
    # having a different channel layout or sample rate.
    write_pcm(wav, samples, channels=2, rate=8000)
    monkeypatch.setattr(asr.config, "AUDIO", tmp_path)
    model_name = asr.config.get("asr_model")

    def transcribe(audio, **options):
        assert isinstance(audio, np.ndarray)
        assert audio.dtype == np.float32 and audio.shape == (1600,)
        assert audio[200] < -0.4 and audio[1200] > 0.2
        assert options == {
            "language": "zh",
            "vad_filter": True,
            "beam_size": 5,
            "condition_on_previous_text": False,
        }
        segments = [
            SimpleNamespace(start=0.1, end=0.15, text=" 首段 "),
            SimpleNamespace(start=2.2, end=3.5, text="末段"),
        ]
        return iter(segments), None

    def get_asset(connection, asset_id):
        assert connection is con and asset_id == video_id
        return {"duration_ms": 3000, "files_json": "{}"}

    writes = []
    con = SimpleNamespace(commit=lambda: writes.append(("commit",)))
    monkeypatch.setattr(asr, "_get_model", lambda: SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(asr.db, "get_asset", get_asset)
    monkeypatch.setattr(asr.db, "replace_segments", lambda connection, *args: writes.append(("segments", connection, *args)))
    monkeypatch.setattr(asr.db, "log_run", lambda connection, *args, **kwargs: writes.append(("log", connection, *args, kwargs)))

    stats = asr.run(con, video_id)

    assert stats["n_segments"] == 2 and stats["model"] == model_name
    assert writes == [
        ("segments", con, video_id, [
            {"id": "asr_0000", "start_ms": 100, "end_ms": 300, "text": "首段"},
            {"id": "asr_0001", "start_ms": 2200, "end_ms": 3000, "text": "末段"},
        ]),
        ("log", con, video_id, "asr", {"model": model_name, "ok": True, "detail": str(stats)}),
        ("commit",),
    ]
