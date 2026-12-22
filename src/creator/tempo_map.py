"""Mapa de tempo e compasso: conversão entre milissegundos e ticks MIDI."""
from bisect import bisect_right
from dataclasses import dataclass
from typing import List, Optional

from src.creator.rbn_specs import TICKS_PER_BEAT

DEFAULT_US_PER_BEAT = 500000  # 120 BPM


@dataclass
class TempoChange:
    tick: int
    us_per_beat: int


@dataclass
class TimeSigChange:
    tick: int
    numerator: int
    denominator: int


def _dedupe_by_tick(items):
    """Ordena por tick (estável) e mantém a última entrada de cada tick."""
    by_tick = {}
    for item in sorted(items, key=lambda x: x.tick):
        by_tick[item.tick] = item
    return [by_tick[t] for t in sorted(by_tick)]


class TempoMap:
    def __init__(self, ticks_per_beat: int = TICKS_PER_BEAT,
                 tempos: Optional[List[TempoChange]] = None,
                 time_sigs: Optional[List[TimeSigChange]] = None):
        self.ticks_per_beat = ticks_per_beat
        valid = [t for t in (tempos or []) if t.us_per_beat > 0]
        self.tempos = _dedupe_by_tick(valid)
        if not self.tempos or self.tempos[0].tick != 0:
            self.tempos.insert(0, TempoChange(0, DEFAULT_US_PER_BEAT))
        self.time_sigs = _dedupe_by_tick(list(time_sigs or []))
        if not self.time_sigs or self.time_sigs[0].tick != 0:
            self.time_sigs.insert(0, TimeSigChange(0, 4, 4))
        self._rebuild()

    def _rebuild(self):
        self._ticks = [t.tick for t in self.tempos]
        self._ms_at = []
        ms = 0.0
        for i, t in enumerate(self.tempos):
            if i > 0:
                prev = self.tempos[i - 1]
                ms += (t.tick - prev.tick) * prev.us_per_beat / self.ticks_per_beat / 1000.0
            self._ms_at.append(ms)

    @classmethod
    def constant(cls, bpm: float, numerator: int = 4, denominator: int = 4) -> "TempoMap":
        return cls(TICKS_PER_BEAT,
                   [TempoChange(0, round(60_000_000 / bpm))],
                   [TimeSigChange(0, numerator, denominator)])

    @classmethod
    def with_first_beat(cls, bpm: float, first_beat_ms: float, numerator: int = 4,
                        denominator: int = 4) -> "TempoMap":
        """Tempo constante cuja grade passa pela primeira batida real do áudio.

        O jogo exige que a grade comece em 0 ms, então só o trecho antes da primeira batida
        ganha um andamento próprio, com um número inteiro de batidas. Se a primeira batida
        vem cedo demais para isso, a batida 0 fica em 0 ms e é esticada até a segunda batida
        real (só a primeira fica fora da grade)."""
        us_beat = round(60_000_000 / bpm)
        beat_ms = us_beat / 1000.0
        first_beat_ms = max(0.0, float(first_beat_ms))
        if first_beat_ms < 1.0:
            return cls.constant(bpm, numerator, denominator)
        if first_beat_ms < 0.75 * beat_ms:
            beats, us_lead = 1, round((first_beat_ms + beat_ms) * 1000)
            pickup = 0
        else:
            beats = max(1, round(first_beat_ms / beat_ms))
            us_lead = round(first_beat_ms * 1000 / beats)
            # Compasso curto no início para o primeiro tempo cair na primeira batida
            pickup = beats % numerator if denominator == 4 else 0
        sigs = [TimeSigChange(0, numerator, denominator)]
        if pickup:
            sigs = [TimeSigChange(0, pickup, 4),
                    TimeSigChange(pickup * TICKS_PER_BEAT, numerator, denominator)]
        return cls(TICKS_PER_BEAT,
                   [TempoChange(0, us_lead), TempoChange(beats * TICKS_PER_BEAT, us_beat)], sigs)

    def tick_to_ms(self, tick: int) -> float:
        i = max(bisect_right(self._ticks, tick) - 1, 0)
        t = self.tempos[i]
        return self._ms_at[i] + (tick - t.tick) * t.us_per_beat / self.ticks_per_beat / 1000.0

    def ms_to_tick(self, ms: float) -> int:
        i = max(bisect_right(self._ms_at, ms) - 1, 0)
        t = self.tempos[i]
        return int(round(t.tick + (ms - self._ms_at[i]) * 1000.0 * self.ticks_per_beat / t.us_per_beat))

    def is_constant(self) -> bool:
        """True quando o mapa tem um só tempo (as conversões são lineares)."""
        return len(self.tempos) == 1

    def beat_grid(self, total_ticks: int) -> list:
        """Batidas (tick, é_primeiro_tempo) até total_ticks, seguindo os compassos do mapa.

        Cada batida dura ticks_per_beat * 4 / denominador; cada mudança de compasso
        começa um compasso novo.
        """
        grid = []
        sigs = self.time_sigs
        for i, sig in enumerate(sigs):
            seg_end = min(sigs[i + 1].tick if i + 1 < len(sigs) else total_ticks, total_ticks)
            beat_len = self.ticks_per_beat * 4 / sig.denominator
            num = max(1, sig.numerator)
            k = 0
            tick = sig.tick
            while tick < seg_end:
                grid.append((tick, k % num == 0))
                k += 1
                tick = sig.tick + int(round(k * beat_len))
        return grid

    def beats_ms(self, end_ms: float) -> list:
        """Batidas (ms, é_primeiro_tempo) de 0 até end_ms (inclusive)."""
        total = self.ms_to_tick(end_ms) + 1
        return [(self.tick_to_ms(t), down) for t, down in self.beat_grid(total)]

    def snap_ms(self, ms: float, division: int = 1) -> float:
        """Posição (ms) da subdivisão de batida mais próxima: `division` partes por batida,
        contadas a partir do início do compasso vigente."""
        tick = self.ms_to_tick_exact(ms)
        i = max(bisect_right([s.tick for s in self.time_sigs], tick) - 1, 0)
        sig = self.time_sigs[i]
        step = self.ticks_per_beat * 4.0 / sig.denominator / max(1, int(division))
        snapped = sig.tick + round((tick - sig.tick) / step) * step
        return self.tick_to_ms(max(0.0, snapped))

    def ms_to_tick_exact(self, ms: float) -> float:
        """Tick (fracionário, sem arredondar) correspondente a `ms`."""
        i = max(bisect_right(self._ms_at, ms) - 1, 0)
        t = self.tempos[i]
        return t.tick + (ms - self._ms_at[i]) * 1000.0 * self.ticks_per_beat / t.us_per_beat

    def initial_bpm(self) -> float:
        return 60_000_000 / self.tempos[0].us_per_beat

    def rescaled(self, ticks_per_beat: int) -> "TempoMap":
        """Novo mapa com outra resolução, preservando os tempos em ms."""
        f = ticks_per_beat / self.ticks_per_beat
        return TempoMap(
            ticks_per_beat,
            [TempoChange(int(round(t.tick * f)), t.us_per_beat) for t in self.tempos],
            [TimeSigChange(int(round(s.tick * f)), s.numerator, s.denominator) for s in self.time_sigs],
        )

    def to_dict(self) -> dict:
        return {
            "ticks_per_beat": self.ticks_per_beat,
            "tempos": [[t.tick, t.us_per_beat] for t in self.tempos],
            "time_sigs": [[s.tick, s.numerator, s.denominator] for s in self.time_sigs],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TempoMap":
        return cls(
            int(d.get("ticks_per_beat", TICKS_PER_BEAT)),
            [TempoChange(int(a), int(b)) for a, b in d.get("tempos", [])],
            [TimeSigChange(int(a), int(b), int(c)) for a, b, c in d.get("time_sigs", [])],
        )
