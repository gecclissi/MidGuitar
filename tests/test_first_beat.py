"""As notas geradas caem na batida real do áudio.

Antes a grade começava sempre em 0 ms e o BPM era arredondado para inteiro: com a primeira
batida em 0,25 s tudo saía ~218 ms fora, e a 123,4 BPM o erro crescia ao longo da música.
"""

import mido
import numpy as np
import pytest
import soundfile as sf

from src.creator.auto_charter import auto_generate_chart
from src.creator.chart_model import ChartSong
from src.creator.mogg_generator import analyze_audio_file
from src.creator.tempo_map import TempoChange, TempoMap

TOL_MS = 25


def _beats(path, bpm, first_s, seconds=90, sr=44100):
    """Bumbo/caixa alternados a partir de first_s; devolve os tempos reais das batidas (ms)."""
    x = np.zeros(int(sr * seconds), dtype="float32")
    n = np.arange(int(sr * 0.07)) / sr
    times = np.arange(first_s, seconds - 1, 60.0 / bpm)
    for k, t in enumerate(times):
        i = int(round(t * sr))
        x[i:i + len(n)] += (0.8 * np.sin(2 * np.pi * (60 if k % 2 == 0 else 1800) * n)
                            * np.exp(-n * 40)).astype("float32")
    sf.write(path, x, sr)
    return times * 1000.0


def _song(path, bpm=120.0):
    s = ChartSong(title="t", artist="a", bpm=bpm)
    s.audio_path = path
    return s


def _expert_times(notes):
    return np.array(sorted({n.time_ms for n in notes
                            if n.difficulty == "Expert" and n.lane not in ("overdrive", "solo")}))


def _worst_error(times, truth):
    return max(np.abs(truth - t).min() for t in times)


CASES = [(120, 0.0, 44100), (128, 0.25, 44100), (128, 1.3, 48000), (123.4, 0.0, 44100),
         (128.5, 0.4, 22050), (97.3, 5.17, 44100), (171.6, 0.05, 48000)]


@pytest.mark.parametrize("bpm,first_s,sr", CASES)
def test_generated_notes_fall_on_real_beats(tmp_path, bpm, first_s, sr):
    p = str(tmp_path / "a.wav")
    truth = _beats(p, bpm, first_s, sr=sr)
    s = _song(p)
    auto_generate_chart(s, selected_instruments=["bass"])
    times = _expert_times(s.bass_notes)
    assert len(times) > 80
    assert _worst_error(times, truth) <= TOL_MS


def test_bpm_keeps_decimals(tmp_path):
    p = str(tmp_path / "a.wav")
    _beats(p, 123.4, 0.0)
    assert analyze_audio_file(p)["bpm"] == pytest.approx(123.4, abs=0.03)


def test_measure_starts_on_first_beat_of_audio(tmp_path):
    p = str(tmp_path / "a.wav")
    truth = _beats(p, 128, 1.3)
    s = _song(p)
    auto_generate_chart(s, selected_instruments=["keys"])
    downs = [ms for ms, d in s.get_tempo_map().beats_ms(20000) if d]
    assert min(abs(ms - truth[0]) for ms in downs) <= TOL_MS
    # teclado gera um acorde por compasso: sempre no primeiro tempo
    for t in _expert_times(s.keys_notes)[:5]:
        assert min(abs(ms - t) for ms in downs) <= 2


def test_bpm_typed_by_user_still_finds_the_beat(tmp_path):
    p = str(tmp_path / "a.wav")
    truth = _beats(p, 128, 0.25)
    s = _song(p, bpm=64.0)
    auto_generate_chart(s, selected_instruments=["bass"])
    assert s.bpm == 64.0
    assert _worst_error(_expert_times(s.bass_notes), truth) <= TOL_MS


def test_exported_midi_keeps_notes_on_grid_and_in_sync(tmp_path):
    from src.creator.midi_generator import generate_rbn_midi, save_midi
    p = str(tmp_path / "a.wav")
    truth = _beats(p, 123.4, 0.9)
    s = _song(p)
    auto_generate_chart(s, selected_instruments=["bass"])
    out = str(tmp_path / "notes.mid")
    save_midi(generate_rbn_midi(s), out)
    mid = mido.MidiFile(out)
    track = next(t for t in mid.tracks if t.name == "PART BASS")
    tick, ticks = 0, []
    for m in track:
        tick += m.time
        if m.type == "note_on" and m.velocity > 0 and 96 <= m.note <= 100:
            ticks.append(tick)
    assert len(ticks) > 80
    assert all(min(t % 480, 480 - t % 480) <= 2 for t in ticks)
    now, in_ms = 0.0, []
    for m in mid:   # mido aplica o mapa de tempo do arquivo
        now += m.time
        if m.type == "note_on" and m.velocity > 0 and 96 <= m.note <= 100:
            in_ms.append(now * 1000)
    assert _worst_error(in_ms, truth) <= TOL_MS


@pytest.mark.parametrize("first", [0.0, 20.0, 250.0, 400.0, 1300.0, 5170.0, 60000.0])
def test_lead_in_map_hits_first_beat_with_playable_tempo(first):
    s = ChartSong(bpm=128.0, first_beat_ms=first)
    tm = s.get_tempo_map()
    beat = 60000 / 128
    ms = [b for b, _d in tm.beats_ms(first + 20 * beat)]
    for k in range(1, 10):
        assert min(abs(b - (first + k * beat)) for b in ms) < 1
    assert all(60 <= 60e6 / t.us_per_beat <= 200 for t in tm.tempos)


def test_first_beat_is_saved_in_project():
    s = ChartSong(bpm=128.0, first_beat_ms=250.0)
    assert ChartSong.from_dict(s.to_dict()).first_beat_ms == 250.0


def test_imported_tempo_map_is_not_replaced(tmp_path):
    p = str(tmp_path / "a.wav")
    _beats(p, 128, 0.25)
    tm = TempoMap(480, [TempoChange(0, 500000), TempoChange(3840, 400000)])
    s = _song(p)
    s.tempo_map = tm
    auto_generate_chart(s, selected_instruments=["bass"])
    assert s.get_tempo_map() is tm


def test_silent_audio_starts_grid_at_zero(tmp_path):
    p = str(tmp_path / "a.wav")
    sf.write(p, np.zeros(44100 * 10, dtype="float32"), 44100)
    assert analyze_audio_file(p)["first_beat_ms"] == 0.0
