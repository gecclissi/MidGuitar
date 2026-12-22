"""Áudio do Rock Band (RB3/PS3/Xbox/PS4): um único .mogg multicanal a partir dos stems.

Os canais seguem a ordem que o Magma C3 usa nas referências reais
(bateria, baixo, guitarra, vocais, teclado, acompanhamento) e o layout devolvido
alimenta o songs.dta (`tracks`, `tracks_count`, `pans`, `vols`, `cores`), de modo
que o DTA declara exatamente os canais que existem no .mogg.

Regras:
- todo stem vira estéreo (mono é duplicado) e é reamostrado para 44100 Hz;
- stems do mesmo instrumento são somados (drums_1..4 -> um par estéreo, mix drums0);
- stem de instrumento sem notas no chart, "song", "rhythm" e nomes desconhecidos vão
  para o acompanhamento (backing), que nunca é silenciado no jogo; "crowd" é ignorado;
- sem stems (ou um só): mix estéreo de 2 canais, como acompanhamento;
- instrumento com notas mas sem canal próprio aponta para um par de canais mudo no fim
  do .mogg: sem nenhum canal em `tracks`, o Rock Band 3 trava ao abrir a música nesse
  instrumento; apontando para o mix, errar uma nota calaria a música inteira.
"""
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from src.creator.audio_resample import RB_SAMPLE_RATE, read_audio

# Ordem dos canais e do tracks_count (Magma C3): bateria, baixo, guitarra, vocais, teclado + backing
INSTRUMENT_ORDER = ("drum", "bass", "guitar", "vocals", "keys")
BACKING = "backing"

_STEM_KIND = {
    "drums": "drum", "drum": "drum", "drums_1": "drum", "drums_2": "drum",
    "drums_3": "drum", "drums_4": "drum", "kick": "drum", "snare": "drum", "kit": "drum",
    "bass": "bass", "guitar": "guitar",
    "vocals": "vocals", "vocal": "vocals", "vocals_1": "vocals", "vocals_2": "vocals",
    "keys": "keys",
    "crowd": "crowd",
}


def classify_stem(path: str) -> str:
    """Instrumento do stem pelo nome do arquivo (padrão Clone Hero); resto é backing."""
    base = os.path.splitext(os.path.basename(path))[0].strip().lower()
    return _STEM_KIND.get(base, BACKING)


def _has_harmonies(song) -> bool:
    for t in getattr(song, "passthrough_tracks", None) or []:
        if (t.get("name") or "").strip().upper().startswith("HARM") and any(
                e[1].get("type") == "note_on" for e in t.get("events", [])):
            return True
    return False


def charted_instruments(song) -> Dict[str, bool]:
    """Quais instrumentos do Rock Band têm notas (5 lanes ou Pro)."""
    return {
        "drum": bool(song.drum_notes),
        "bass": bool(song.bass_notes or getattr(song, "pro_bass_notes", None)),
        "guitar": bool(song.guitar_notes or getattr(song, "pro_guitar_notes", None)),
        "vocals": bool(song.vocal_notes) or _has_harmonies(song),
        "keys": bool(song.keys_notes or getattr(song, "pro_keys_notes", None)),
    }


@dataclass
class AudioLayout:
    """Canais do .mogg e como o songs.dta os declara."""
    channels: int = 2
    tracks: Dict[str, List[int]] = field(default_factory=dict)   # instrumento -> canais
    backing: List[int] = field(default_factory=list)
    pans: List[float] = field(default_factory=list)
    vols: List[float] = field(default_factory=list)
    drum_mix: int = 0
    multitrack: bool = False
    silent: List[int] = field(default_factory=list)   # par mudo dos instrumentos sem stem

    @property
    def cores(self) -> List[int]:
        return [-1] * self.channels

    @property
    def tracks_count(self) -> List[int]:
        # Com o par mudo (dividido entre instrumentos), a contagem por instrumento não vale
        if not self.multitrack or self.silent:
            return []
        return [len(self.tracks.get(i, [])) for i in INSTRUMENT_ORDER] + [len(self.backing)]


def single_mix_layout(charted: Optional[Dict[str, bool]] = None) -> AudioLayout:
    """Mix estéreo único: os 2 canais são acompanhamento (backing) e os instrumentos com
    notas apontam para um par mudo (ver add_silent_pair)."""
    charted = charted if charted is not None else {i: True for i in INSTRUMENT_ORDER}
    layout = AudioLayout(channels=2, tracks={}, backing=[0, 1],
                         pans=[-1.0, 1.0], vols=[-1.5, -1.5])
    add_silent_pair(layout, charted)
    return layout


def add_silent_pair(layout: AudioLayout, charted: Dict[str, bool]) -> bool:
    """Aponta os instrumentos com notas e sem canal para 2 canais mudos no fim do .mogg.

    Devolve True se o par foi acrescentado (o áudio precisa ganhar os 2 canais)."""
    missing = [i for i in INSTRUMENT_ORDER if charted.get(i) and not layout.tracks.get(i)]
    if not missing:
        return False
    layout.silent = [layout.channels, layout.channels + 1]
    for inst in missing:
        layout.tracks[inst] = list(layout.silent)
    layout.channels += 2
    layout.pans = list(layout.pans) + [-1.0, 1.0]
    layout.vols = list(layout.vols) + [0.0, 0.0]
    return True


def _write_with_silent_pair(src_ogg: str, dest_ogg: str, block: int = 65536):
    """Regrava `src_ogg` com 2 canais mudos a mais no fim (em blocos, para músicas longas)."""
    import soundfile as sf
    with sf.SoundFile(src_ogg) as fin, sf.SoundFile(
            dest_ogg, "w", samplerate=fin.samplerate, channels=fin.channels + 2,
            format="OGG", subtype="VORBIS") as fout:
        while True:
            data = fin.read(block, dtype="float32", always_2d=True)
            if not len(data):
                break
            fout.write(np.pad(np.clip(data, -1.0, 1.0), ((0, 0), (0, 2))))


def plan_groups(stems: List[str], charted: Dict[str, bool]) -> Dict[str, List[str]]:
    """Agrupa os stems por destino (instrumento ou backing), na ordem dos canais."""
    groups: Dict[str, List[str]] = {}
    for p in stems:
        kind = classify_stem(p)
        if kind == "crowd":
            continue
        if kind != BACKING and not charted.get(kind):
            kind = BACKING
        groups.setdefault(kind, []).append(p)
    order = list(INSTRUMENT_ORDER) + [BACKING]
    return {k: groups[k] for k in order if k in groups}


def layout_for_groups(groups: Dict[str, List[str]]) -> AudioLayout:
    lay = AudioLayout(multitrack=True)
    ch = 0
    for kind in groups:
        pair = [ch, ch + 1]
        if kind == BACKING:
            lay.backing = pair
        else:
            lay.tracks[kind] = pair
        ch += 2
    lay.channels = ch
    lay.pans = [-1.0, 1.0] * (ch // 2)
    lay.vols = [0.0] * ch
    return lay


def _existing(paths) -> List[str]:
    out = []
    for p in paths or []:
        if p and os.path.isfile(p) and os.path.abspath(p) not in [os.path.abspath(q) for q in out]:
            out.append(p)
    return out


def _mixdown(paths: List[str], dest_ogg: str, silent: bool = False) -> bool:
    from src.creator.mogg_generator import write_vorbis
    total = None
    for p in paths:
        data = read_audio(p, RB_SAMPLE_RATE, channels=2)
        if total is None:
            total = data
        else:
            if len(data) > len(total):
                data, total = total, data
            total[:len(data)] += data
    if total is None:
        return False
    if silent:
        total = np.pad(total, ((0, 0), (0, 2)))
    write_vorbis(dest_ogg, total, RB_SAMPLE_RATE)
    return True


def _write_multitrack_ogg(groups: Dict[str, List[str]], dest_ogg: str, work_dir: str,
                          silent: bool = False) -> int:
    """Grava o Ogg Vorbis multicanal (2 canais por grupo, mais o par mudo se silent=True).
    Devolve o número de canais."""
    from src.creator.mogg_generator import write_vorbis
    channels = 2 * len(groups) + (2 if silent else 0)
    decoded = []
    for gi, (_kind, paths) in enumerate(groups.items()):
        for p in paths:
            data = read_audio(p, RB_SAMPLE_RATE, channels=2)
            raw = os.path.join(work_dir, "stem_%d.f32" % len(decoded))
            data.astype(np.float32).tofile(raw)
            decoded.append((gi, raw, len(data)))
            del data
    frames = max(n for _g, _r, n in decoded)
    # Soma dos grupos num arquivo mapeado em disco (não cabe tudo na RAM em músicas longas)
    mix_path = os.path.join(work_dir, "mix.f32")
    mix = np.memmap(mix_path, dtype=np.float32, mode="w+", shape=(frames, channels))
    for gi, raw, n in decoded:
        data = np.fromfile(raw, dtype=np.float32).reshape(n, 2)
        mix[:n, 2 * gi:2 * gi + 2] += data
        del data
        os.remove(raw)
    mix.flush()
    write_vorbis(dest_ogg, mix, RB_SAMPLE_RATE)
    del mix
    return channels


def _same_paths(a, b) -> bool:
    norm = lambda ps: sorted(os.path.normcase(os.path.abspath(p)) for p in ps or [] if p)
    return norm(a) == norm(b)


def source_mogg_for_export(song, audio_source_path: str = None) -> Optional[dict]:
    """song.source_mogg quando o áudio da música ainda é o do .mogg importado
    (mesmo mix, mesmos stems e o Ogg multicanal ainda no cache); senão None."""
    src = getattr(song, "source_mogg", None) or {}
    ogg, mix = src.get("ogg"), src.get("mix")
    if not (ogg and mix and src.get("tracks") and os.path.isfile(ogg)):
        return None
    if audio_source_path and not _same_paths([audio_source_path], [mix]):
        return None
    if not _same_paths([getattr(song, "audio_path", None)], [mix]):
        return None
    if not _same_paths(getattr(song, "audio_stems", None), src.get("stems")):
        return None
    return src


def build_rb_mogg(song, dest_mogg: str, audio_source_path: str = None, multitrack: bool = True,
                  charted: Optional[Dict[str, bool]] = None) -> Optional[AudioLayout]:
    """Gera `dest_mogg` (0x0A, Vorbis 44100 Hz) e devolve o layout de canais.

    Com 2+ stems e multitrack=True: .mogg multicanal; senão, mix estéreo (os stems
    são somados quando não há mix). Áudio vindo de um .mogg importado (song.source_mogg)
    e multitrack=True: mantém os canais e o layout originais. None se não houver áudio."""
    from src.creator.mogg_generator import create_unencrypted_mogg
    charted = charted if charted is not None else charted_instruments(song)
    source = source_mogg_for_export(song, audio_source_path) if multitrack else None
    if source is not None:
        # .mogg importado: os canais originais vão sem regravar, com o layout do songs.dta
        from src.creator.mogg_import import audio_layout_from_source
        # (só regrava para acrescentar o par mudo de instrumento sem canal)
        layout = audio_layout_from_source(source, charted)
        if not add_silent_pair(layout, charted):
            if create_unencrypted_mogg(source["ogg"], dest_mogg):
                return layout
        else:
            fd, padded = tempfile.mkstemp(suffix=".ogg", prefix="midguitar_mogg_")
            os.close(fd)
            try:
                _write_with_silent_pair(source["ogg"], padded)
                if create_unencrypted_mogg(padded, dest_mogg):
                    return layout
            except Exception as e:
                print("[RBMogg] Erro ao acrescentar canais mudos: %s" % e)
            finally:
                os.remove(padded)
    stems = _existing(getattr(song, "audio_stems", None))
    mix = audio_source_path or getattr(song, "audio_path", None)
    mix = mix if mix and os.path.isfile(mix) else None
    mix_in_stems = mix is not None and os.path.abspath(mix) in [os.path.abspath(p) for p in stems]
    work = tempfile.mkdtemp(prefix="midguitar_mogg_")
    try:
        from src.creator.mogg_generator import convert_audio_to_ogg, is_mogg_file
        ogg = os.path.join(work, "audio.ogg")
        if len(stems) > 1 and multitrack:
            # Mix completo separado dos stems (ex.: song.ogg do Clone Hero) = acompanhamento
            sources = stems + ([mix] if mix is not None and not mix_in_stems and not is_mogg_file(mix) else [])
            groups = plan_groups(sources, charted)
            if not groups:
                return None
            layout = layout_for_groups(groups)
            silent = add_silent_pair(layout, charted)
            _write_multitrack_ogg(groups, ogg, work, silent=silent)
        else:
            layout = single_mix_layout(charted)
            if mix is not None and not mix_in_stems:
                source_audio = mix
                if is_mogg_file(mix):
                    source_audio = os.path.join(work, "mix.ogg")
                    if not convert_audio_to_ogg(mix, source_audio):
                        return None
                if not _mixdown([source_audio], ogg, silent=bool(layout.silent)):
                    return None
            elif stems:
                if not _mixdown(stems, ogg, silent=bool(layout.silent)):
                    return None
            else:
                return None
        if not create_unencrypted_mogg(ogg, dest_mogg):
            return None
        return layout
    except Exception as e:
        print("[RBMogg] Erro ao gerar .mogg: %s" % e)
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)
