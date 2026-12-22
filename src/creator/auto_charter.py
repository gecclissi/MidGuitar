"""
Gerador Inteligente Automático de Notas (Auto-Charter).
Gera automaticamente todas as trilhas e notas musicais sincronizadas ao BPM:
- 🎸 Guitarra (5 botões com acordes, solos e HOPOs)
- 🎸 Baixo (grooves de fundamental e pulso rítmico)
- 🥁 Bateria (bumbo, caixa, chimbal, pratos, viradas e fills)
- 🎹 Teclado (Keys com pads harmônicos e arpejos)
- 🎸 Pro Guitar (6 cordas / digitação real)
- 🎹 Pro Keys (teclas reais de piano)
- 🌟 Marcadores de Seções (intro, verso, refrão, solo) e Overdrive!
Gera automaticamente para todas as dificuldades (Expert, Hard, Medium, Easy).
"""

import math
from typing import List, Tuple
from src.creator.chart_model import ChartSong, NoteEvent, TextEvent, VocalNote, ProGuitarNote, ProKeysNote

def get_audio_duration_ms(audio_path: str) -> int:
    """Tenta obter a duração real em milissegundos do arquivo de áudio."""
    try:
        from src.creator.mogg_generator import analyze_audio_file
        info = analyze_audio_file(audio_path)
        if info.get("duration_ms", 0) > 5000:
            return int(info["duration_ms"])
    except Exception:
        pass
    try:
        import pygame
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        snd = pygame.mixer.Sound(audio_path)
        dur_sec = snd.get_length()
        if dur_sec > 5.0:
            return int(dur_sec * 1000)
    except Exception:
        pass
    return 180000 # 3 minutos padrão

# Listas geradas na linha do tempo virtual (vocais seguem o mapa em lyric_processor)
_WARPED_LISTS = ("guitar_notes", "bass_notes", "drum_notes", "keys_notes", "pro_guitar_notes",
                 "pro_bass_notes", "pro_keys_notes", "events")


def auto_generate_chart(
    song: ChartSong,
    total_duration_ms: int = 180000,
    selected_instruments: List[str] = None,
    intensity: str = "Rock",
    generate_all_diffs: bool = True,
    clear_existing: bool = True
) -> ChartSong:
    """
    Gera automaticamente notas completas, rítmicas e musicais sincronizadas com o BPM e energia do áudio.
    Se clear_existing for False, preserva as trilhas que já possuem notas!
    REGRA DE OURO DO MICROFONE: Se a música NÃO possuir letra (lyrics_raw vazio), NÃO gera vocais falsos!
    """
    if isinstance(total_duration_ms, list):
        selected_instruments = total_duration_ms
        total_duration_ms = 180000

    first_sound_ms = 2000
    last_sound_ms = total_duration_ms - 2000
    energy_windows = []

    if song.audio_path:
        try:
            from src.creator.mogg_generator import analyze_audio_file, estimate_first_beat_ms
            info = analyze_audio_file(song.audio_path)
            if info.get("duration_ms", 0) > 5000:
                total_duration_ms = int(info["duration_ms"])
                song.duration_ms = total_duration_ms
                first_sound_ms = max(500, int(info.get("first_sound_ms", 2000)))
                last_sound_ms = min(total_duration_ms - 500, int(info.get("last_sound_ms", total_duration_ms - 2000)))
                energy_windows = info.get("energy_windows", [])
                # Se o BPM ainda estava no padrão (120.0), usa o BPM real detectado do áudio!
                # Mapa de tempo importado tem prioridade: a grade dele já segue a música.
                if song.tempo_map is None or song.get_tempo_map() is not song.tempo_map:
                    if abs(song.bpm - 120.0) < 0.1 and info.get("bpm"):
                        song.bpm = float(info["bpm"])
                    if abs(song.bpm - info["bpm"]) < 0.005:
                        song.first_beat_ms = float(info["first_beat_ms"])
                    else:  # BPM escolhido pelo usuário: procura a batida para esse BPM
                        song.first_beat_ms = estimate_first_beat_ms(
                            song.audio_path, max(30.0, song.bpm), info["first_sound_ms"])
        except Exception:
            detected_dur = get_audio_duration_ms(song.audio_path)
            if detected_dur > 10000:
                total_duration_ms = detected_dur
                song.duration_ms = total_duration_ms
                last_sound_ms = total_duration_ms - 2000

    if selected_instruments is None:
        selected_instruments = ["guitar", "bass", "drum", "keys", "pro_guitar", "pro_bass", "pro_keys"]

    # Validação estrita do Microfone: Sem letra = Sem microfone!
    has_real_lyrics = bool(song.lyrics_raw and song.lyrics_raw.strip())
    if "vocals" in selected_instruments and not has_real_lyrics:
        selected_instruments = [inst for inst in selected_instruments if inst != "vocals"]
        if clear_existing:
            song.vocal_notes.clear()

    bpm = max(30.0, song.bpm)
    # Música com mapa de tempo (várias mudanças de BPM): as notas são geradas numa linha do
    # tempo virtual a 120 BPM (batidas em ms inteiros) e depois cada posição musical é
    # convertida para o tempo real pelo mapa, caindo nas batidas reais da música.
    tm = song.get_tempo_map()
    warp = None
    v_total_ms = total_duration_ms
    if not tm.is_constant():
        v_ticks_per_ms = tm.ticks_per_beat / 500.0
        # Sem mapa importado, o compasso 1 começa na primeira batida do áudio (o que vem antes
        # é só a entrada criada por TempoMap.with_first_beat)
        origin = 0
        if tm is not song.tempo_map and tm.tick_to_ms(tm.tempos[1].tick) <= song.first_beat_ms + 1:
            origin = tm.tempos[1].tick

        def warp(v_ms: float) -> int:
            return int(round(tm.tick_to_ms(origin + v_ms * v_ticks_per_ms)))

        v_total_ms = max(0.0, tm.ms_to_tick_exact(total_duration_ms) - origin) / v_ticks_per_ms
        bpm = 120.0
    beat_ms = (60.0 / bpm) * 1000.0          # Tempo de 1 semínima (1 batida)
    measure_ms = beat_ms * 4.0               # Tempo de 1 compasso (4/4)
    eighth_ms = beat_ms / 2.0                # Tempo de 1 colcheia
    total_measures = max(4, int(v_total_ms / measure_ms))

    def _is_silent_at(t_ms: int) -> bool:
        if warp is not None:
            t_ms = warp(t_ms)
        # Folga: a batida detectada pode ficar alguns ms antes do início medido do som
        if t_ms < first_sound_ms - 50 or t_ms > last_sound_ms:
            return True
        if energy_windows:
            idx = min(len(energy_windows) - 1, max(0, int(t_ms // 500)))
            if energy_windows[idx] < 0.04:
                return True
        return False

    # Notas que já existiam (não são convertidas pelo mapa de tempo no fim)
    _existing = [n for attr in _WARPED_LISTS for n in getattr(song, attr)]
    _existing_ids = {id(n) for n in _existing}

    # 1. Limpa trilhas (se clear_existing for True, limpa TODAS as trilhas para respeitar 100% os checkboxes marcados!)
    if clear_existing:
        for all_inst in ["guitar", "bass", "drum", "keys", "pro_guitar", "pro_bass", "pro_keys"]:
            song.clear_track(all_inst)
        if "vocals" not in selected_instruments:
            song.vocal_notes.clear()
    if clear_existing or not song.events:
        song.events.clear()
        # 2. Gera Seções Musicais (EVENTS)
        song.events.append(TextEvent(time_ms=0, text="[music_start]"))
        m_intro = min(4, total_measures // 8)
        m_verse1 = m_intro + min(8, total_measures // 5)
        m_chorus1 = m_verse1 + min(8, total_measures // 5)
        m_verse2 = m_chorus1 + min(8, total_measures // 5)
        m_solo = m_verse2 + min(6, total_measures // 6)
        m_chorus2 = m_solo + min(8, total_measures // 5)

        song.events.append(TextEvent(time_ms=int(m_intro * measure_ms), text="[section intro]"))
        song.events.append(TextEvent(time_ms=int(m_verse1 * measure_ms), text="[section verse1]"))
        song.events.append(TextEvent(time_ms=int(m_chorus1 * measure_ms), text="[section chorus1]"))
        song.events.append(TextEvent(time_ms=int(m_verse2 * measure_ms), text="[section verse2]"))
        song.events.append(TextEvent(time_ms=int(m_solo * measure_ms), text="[section solo]"))
        song.events.append(TextEvent(time_ms=int(m_chorus2 * measure_ms), text="[section chorus2]"))
        song.events.append(TextEvent(time_ms=max(0, int(v_total_ms) - 4000), text="[section outro]"))
    else:
        m_intro = min(4, total_measures // 8)
        m_verse1 = m_intro + min(8, total_measures // 5)
        m_chorus1 = m_verse1 + min(8, total_measures // 5)
        m_verse2 = m_chorus1 + min(8, total_measures // 5)
        m_solo = m_verse2 + min(6, total_measures // 6)
        m_chorus2 = m_solo + min(8, total_measures // 5)

    # Progressões de Acordes Simbolizadas (0=Verde, 1=Vermelho, 2=Amarelo, 3=Azul, 4=Laranja)
    chord_progression = [0, 2, 3, 1] # I - V - vi - IV clássico do Rock/Pop
    lanes_5 = ["green", "red", "yellow", "blue", "orange"]

    # 3. GERAR BATERIA
    if "drum" in selected_instruments and (clear_existing or not song.drum_notes):
        song.clear_track("drum")
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            is_chorus = (m >= m_chorus1 and m < m_verse2) or (m >= m_chorus2)
            is_solo = (m >= m_solo and m < m_chorus2)
            is_fill_measure = (m % 8 == 7)

            if m % 4 == 0 or is_chorus and m % 2 == 0:
                song.add_note("drum", NoteEvent(time_ms=m_start, lane="green", duration_ms=160, difficulty="Expert"))

            if is_fill_measure:
                song.add_note("drum", NoteEvent(time_ms=int(m_start + 2 * beat_ms), lane="snare", duration_ms=120, difficulty="Expert"))
                song.add_note("drum", NoteEvent(time_ms=int(m_start + 2.5 * beat_ms), lane="yellow", duration_ms=120, difficulty="Expert"))
                song.add_note("drum", NoteEvent(time_ms=int(m_start + 3 * beat_ms), lane="blue", duration_ms=120, difficulty="Expert"))
                song.add_note("drum", NoteEvent(time_ms=int(m_start + 3.5 * beat_ms), lane="snare", duration_ms=120, difficulty="Expert"))
            else:
                song.add_note("drum", NoteEvent(time_ms=m_start, lane="kick", duration_ms=160, difficulty="Expert"))
                song.add_note("drum", NoteEvent(time_ms=int(m_start + 2 * beat_ms), lane="kick", duration_ms=160, difficulty="Expert"))

                song.add_note("drum", NoteEvent(time_ms=int(m_start + 1 * beat_ms), lane="snare", duration_ms=160, difficulty="Expert"))
                song.add_note("drum", NoteEvent(time_ms=int(m_start + 3 * beat_ms), lane="snare", duration_ms=160, difficulty="Expert"))

                cymbal_lane = "blue" if is_chorus else "yellow"
                for b8 in range(8):
                    t8 = int(m_start + b8 * eighth_ms)
                    if not _is_silent_at(t8):
                        song.add_note("drum", NoteEvent(time_ms=t8, lane=cymbal_lane, duration_ms=120, difficulty="Expert"))

                if m % 16 == 8:
                    od_note = NoteEvent(time_ms=m_start, lane="overdrive", duration_ms=int(2 * measure_ms), difficulty="Expert", is_overdrive=True)
                    song.add_note("drum", od_note)

    # 4. GERAR BAIXO
    if "bass" in selected_instruments and (clear_existing or not song.bass_notes):
        song.clear_track("bass")
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            root_idx = chord_progression[m % len(chord_progression)]
            root_lane = lanes_5[root_idx]

            for b in range(4):
                t_beat = int(m_start + b * beat_ms)
                if _is_silent_at(t_beat):
                    continue
                active_lane = root_lane if b < 3 else lanes_5[(root_idx + 1) % len(lanes_5)]
                song.add_note("bass", NoteEvent(time_ms=t_beat, lane=active_lane, duration_ms=int(beat_ms * 0.75), difficulty="Expert"))

    # 5. GERAR GUITARRA (5 CASAS)
    if "guitar" in selected_instruments and (clear_existing or not song.guitar_notes):
        song.clear_track("guitar")
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            root_idx = chord_progression[m % len(chord_progression)]
            is_chorus = (m >= m_chorus1 and m < m_verse2) or (m >= m_chorus2)
            is_solo = (m >= m_solo and m < m_chorus2)

            if is_solo:
                solo_marker = NoteEvent(time_ms=m_start, lane="solo", duration_ms=int(measure_ms), difficulty="Expert")
                song.add_note("guitar", solo_marker)
                for s in range(8):
                    t_solo = int(m_start + s * eighth_ms)
                    if _is_silent_at(t_solo):
                        continue
                    note_lane = lanes_5[(s * 2 + root_idx) % 5]
                    is_hopo = (s % 2 != 0)
                    dur = int(eighth_ms * 0.9) if s != 7 else int(beat_ms * 1.5)
                    song.add_note("guitar", NoteEvent(time_ms=t_solo, lane=note_lane, duration_ms=dur, difficulty="Expert", is_hopo=is_hopo))
            elif is_chorus:
                lane_1 = lanes_5[root_idx]
                lane_2 = lanes_5[(root_idx + 1) % 5]
                for b in range(4):
                    t_beat = int(m_start + b * beat_ms)
                    if _is_silent_at(t_beat):
                        continue
                    dur = int(beat_ms * 0.8)
                    song.add_note("guitar", NoteEvent(time_ms=t_beat, lane=lane_1, duration_ms=dur, difficulty="Expert"))
                    song.add_note("guitar", NoteEvent(time_ms=t_beat, lane=lane_2, duration_ms=dur, difficulty="Expert"))
            else:
                lane_1 = lanes_5[root_idx]
                for b in [0, 1.5, 2.5, 3]:
                    t_note = int(m_start + b * beat_ms)
                    if _is_silent_at(t_note):
                        continue
                    song.add_note("guitar", NoteEvent(time_ms=t_note, lane=lane_1, duration_ms=int(beat_ms * 0.7), difficulty="Expert"))

            if m % 16 == 4:
                song.add_note("guitar", NoteEvent(time_ms=m_start, lane="overdrive", duration_ms=int(2 * measure_ms), difficulty="Expert", is_overdrive=True))

    # 6. GERAR TECLADO (KEYS)
    if "keys" in selected_instruments and (clear_existing or not song.keys_notes):
        song.clear_track("keys")
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            root_idx = chord_progression[m % len(chord_progression)]
            k_lane1 = lanes_5[(root_idx + 2) % 5]
            k_lane2 = lanes_5[(root_idx + 4) % 5]
            dur = int(measure_ms * 0.95)
            song.add_note("keys", NoteEvent(time_ms=m_start, lane=k_lane1, duration_ms=dur, difficulty="Expert"))
            song.add_note("keys", NoteEvent(time_ms=m_start, lane=k_lane2, duration_ms=dur, difficulty="Expert"))

    # 7. GERAR VOCAIS (PART VOCALS) - SOMENTE SE HOUVER LETRA/LEGENDA REAL!
    if "vocals" in selected_instruments and has_real_lyrics and (clear_existing or not song.vocal_notes):
        from src.creator.lyric_processor import align_lyrics_to_song
        start_ms = max(3000, first_sound_ms + int(measure_ms))
        align_lyrics_to_song(song, song.lyrics_raw, start_delay_ms=start_ms,
                             end_ms=max(start_ms + 1000, int(last_sound_ms)))

    # 8. GERAR PRO GUITAR & PRO BASS (PART REAL_GUITAR / PART REAL_BASS - 6 Cordas / 17 Casas)
    pro_root_frets = [0, 3, 5, 7, 2]
    if "pro_guitar" in selected_instruments and (clear_existing or not song.pro_guitar_notes):
        song.pro_guitar_notes.clear()
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            r_fret = pro_root_frets[m % len(pro_root_frets)]
            is_chorus = (m >= m_chorus1 and m < m_verse2) or (m >= m_chorus2)
            is_solo = (m >= m_solo and m < m_chorus2)

            for b in range(4):
                t_beat = int(m_start + b * beat_ms)
                if _is_silent_at(t_beat):
                    continue
                dur = int(beat_ms * 0.8)
                # Expert: Power chord de 3 cordas (tônica + quinta + oitava) ou solo nas cordas agudas
                if is_solo:
                    s_idx = 3 + (b % 3)
                    f_val = r_fret + (b * 2) % 7
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=s_idx, fret=f_val, duration_ms=dur, difficulty="Expert"))
                else:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=dur, difficulty="Expert"))
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=1, fret=r_fret + 2, duration_ms=dur, difficulty="Expert"))
                    if is_chorus:
                        song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=2, fret=r_fret + 2, duration_ms=dur, difficulty="Expert"))

                # Hard: Acorde de 2 cordas (tônica + quinta)
                song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=dur, difficulty="Hard"))
                if b % 2 == 0:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=1, fret=r_fret + 2, duration_ms=dur, difficulty="Hard"))

                # Medium: Notas individuais nos tempos 1 e 3
                if b in [0, 2]:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=int(beat_ms * 1.5), difficulty="Medium"))

                # Easy: Apenas 1 nota fundamental por compasso (tempo 1)
                if b == 0:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=int(measure_ms * 0.8), difficulty="Easy"))

    if "pro_bass" in selected_instruments and (clear_existing or not song.pro_bass_notes):
        song.pro_bass_notes.clear()
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            r_fret = pro_root_frets[m % len(pro_root_frets)]
            for b in range(4):
                t_beat = int(m_start + b * beat_ms)
                if _is_silent_at(t_beat):
                    continue
                dur = int(beat_ms * 0.8)
                song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=dur, difficulty="Expert"), is_bass=True)
                if b in [0, 1, 2]:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=dur, difficulty="Hard"), is_bass=True)
                if b in [0, 2]:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=int(beat_ms * 1.5), difficulty="Medium"), is_bass=True)
                if b == 0:
                    song.add_pro_guitar_note(ProGuitarNote(time_ms=t_beat, string_idx=0, fret=r_fret, duration_ms=int(measure_ms * 0.8), difficulty="Easy"), is_bass=True)

    # 9. GERAR PRO KEYS (PART REAL_KEYS_X / H / M / E - Teclado Real 25 Teclas C3=48 a C5=72)
    pro_keys_chords = [
        (60, 64, 67),  # C Major (Dó - Mi - Sol)
        (67, 71, 62),  # G Major (Sol - Si - Ré)
        (57, 60, 64),  # A Minor (Lá - Dó - Mi)
        (53, 57, 60),  # F Major (Fá - Lá - Dó)
    ]
    if "pro_keys" in selected_instruments and (clear_existing or not song.pro_keys_notes):
        song.pro_keys_notes.clear()
        for m in range(total_measures):
            m_start = int(m * measure_ms)
            if _is_silent_at(m_start):
                continue
            p_root, p_third, p_fifth = pro_keys_chords[m % len(pro_keys_chords)]
            is_chorus = (m >= m_chorus1 and m < m_verse2) or (m >= m_chorus2)

            # Expert: Tríade completa (3 teclas reais) ou arpejo rítmico no refrão
            if is_chorus:
                for b in range(4):
                    t_beat = int(m_start + b * beat_ms)
                    if _is_silent_at(t_beat):
                        continue
                    dur = int(beat_ms * 0.85)
                    song.add_pro_keys_note(ProKeysNote(time_ms=t_beat, pitch=p_root, duration_ms=dur, difficulty="Expert"))
                    song.add_pro_keys_note(ProKeysNote(time_ms=t_beat, pitch=p_third, duration_ms=dur, difficulty="Expert"))
                    if b % 2 == 0:
                        song.add_pro_keys_note(ProKeysNote(time_ms=t_beat, pitch=p_fifth, duration_ms=dur, difficulty="Expert"))
            else:
                dur = int(measure_ms * 0.9)
                song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_root, duration_ms=dur, difficulty="Expert"))
                song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_third, duration_ms=dur, difficulty="Expert"))
                song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_fifth, duration_ms=dur, difficulty="Expert"))

            # Hard: Díade harmônica (Tônica + Terça)
            dur_m = int(measure_ms * 0.9)
            song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_root, duration_ms=dur_m, difficulty="Hard"))
            song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_third, duration_ms=dur_m, difficulty="Hard"))

            # Medium: Nota melódica principal nos tempos 1 e 3
            song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_root, duration_ms=int(beat_ms * 1.8), difficulty="Medium"))
            if not _is_silent_at(int(m_start + 2 * beat_ms)):
                song.add_pro_keys_note(ProKeysNote(time_ms=int(m_start + 2 * beat_ms), pitch=p_third, duration_ms=int(beat_ms * 1.8), difficulty="Medium"))

            # Easy: 1 nota longa por compasso (sem acordes)
            song.add_pro_keys_note(ProKeysNote(time_ms=m_start, pitch=p_root, duration_ms=dur_m, difficulty="Easy"))

    # 9.1 Converte as posições geradas (linha virtual) para o tempo real do mapa
    if warp is not None:
        for attr in _WARPED_LISTS:
            for n in getattr(song, attr):
                if id(n) in _existing_ids:
                    continue
                if hasattr(n, "duration_ms"):
                    end = warp(n.time_ms + n.duration_ms)
                    n.time_ms = warp(n.time_ms)
                    n.duration_ms = max(1, end - n.time_ms)
                else:
                    n.time_ms = warp(n.time_ms)
    del _existing

    # 10. GERAR DIFICULDADES MENORES (Hard, Medium, Easy)
    if generate_all_diffs:
        _generate_lower_difficulties(song, selected_instruments)

    # 11. ATUALIZA RANKING DE DIFICULDADE (0 a 6 estrelas/pontos) AUTOMATICAMENTE
    # Pela densidade real de notas Expert de cada instrumento (ver difficulty.py)
    from src.creator.difficulty import calculate_rankings
    calculate_rankings(song)
    if song.diff_band == 0:
        song.diff_band = 3

    return song


def _generate_lower_difficulties(song: ChartSong, instruments: List[str]):
    """
    Gera as versões Hard, Medium e Easy a partir do Expert conforme os padrões canônicos
    oficiais de Rock Band e Guitar Hero:
    - Hard: Todas as 5 pistas (Verde, Vermelha, Amarela, Azul, Laranja). Mantém acordes duplos.
            Reduz ritmos de 16 avos (solos muito rápidos) para colcheias (8 avos).
    - Medium: 4 pistas principais (Verde, Vermelha, Amarela, Azul). Quase NENHUMA Laranja
              (notas laranjas são transpostas para azul). Apenas acordes simples nos tempos fortes.
    - Easy: 3 pistas principais (Verde, Vermelha, Amarela). Quase NENHUM azul (apenas Verde, Vermelho, Amarelo).
            ESTRITAMENTE NOTAS INDIVIDUAIS (sem nenhum acorde). Ritmo lento e espaçado (mínimo 350ms).
    """
    for inst in instruments:
        if inst in ["vocals", "pro_guitar", "pro_bass", "pro_keys"]:
            continue
        is_drum = inst == "drum"
        # Bateria: bumbo e caixa primeiro; a lane "mais alta" (reduzida no Medium/Easy) é o verde
        lanes_order = ["kick", "snare", "yellow", "blue", "green"] if is_drum else ["green", "red", "yellow", "blue", "orange"]
        top_lane = lanes_order[-1]
        second_lane = "snare" if is_drum else "red"

        track_notes = getattr(song, f"{inst}_notes", [])
        # Mantém apenas as notas Expert (e marcadores especiais de solo/overdrive)
        filtered = [n for n in track_notes if n.difficulty == "Expert" or n.lane in ["overdrive", "solo"]]
        setattr(song, f"{inst}_notes", filtered)

        expert_notes = [n for n in filtered if n.difficulty == "Expert" and n.lane not in ["overdrive", "solo"]]
        if not expert_notes:
            continue

        # Agrupa notas por tempo (para preservar acordes do Expert)
        notes_by_time = {}
        for n in expert_notes:
            notes_by_time.setdefault(n.time_ms, []).append(n)

        sorted_times = sorted(notes_by_time.keys())

        # -------------------------------------------------------------
        # 1. HARD (~75% das notas, 5 cores: G, R, Y, B, O, acordes duplos)
        # -------------------------------------------------------------
        last_hard_time = -1000
        for i, t in enumerate(sorted_times):
            simul_notes = notes_by_time[t]
            # No Hard: elimina apenas subdivisões de 16 avos coladas (< 120ms)
            if t - last_hard_time < 120 and (i % 2 != 0):
                continue
            last_hard_time = t

            sorted_simul = sorted(simul_notes, key=lambda x: lanes_order.index(x.lane) if x.lane in lanes_order else 99)
            chosen = sorted_simul[:2] if len(sorted_simul) > 2 else sorted_simul

            for n in chosen:
                song.add_note(inst, NoteEvent(
                    time_ms=n.time_ms,
                    lane=n.lane,
                    duration_ms=n.duration_ms,
                    difficulty="Hard",
                    is_hopo=n.is_hopo
                ))

        # -------------------------------------------------------------
        # 2. MEDIUM (~45% das notas, 4 cores: G, R, Y, B. Sem Laranja!)
        # -------------------------------------------------------------
        last_med_time = -1000
        for i, t in enumerate(sorted_times):
            if t - last_med_time < 180 or (i % 2 != 0 and (t - last_med_time < 280)):
                continue
            last_med_time = t

            simul_notes = notes_by_time[t]
            first_note = simul_notes[0]
            # Transpõe laranja para azul no Medium
            m_lane = "blue" if first_note.lane == top_lane else first_note.lane
            song.add_note(inst, NoteEvent(
                time_ms=first_note.time_ms,
                lane=m_lane,
                duration_ms=first_note.duration_ms,
                difficulty="Medium"
            ))

            # Acorde duplo simples apenas em tempos fortes
            if len(simul_notes) > 1 and i % 4 == 0:
                sec_lane = "blue" if simul_notes[1].lane == top_lane else simul_notes[1].lane
                if sec_lane != m_lane:
                    song.add_note(inst, NoteEvent(
                        time_ms=simul_notes[1].time_ms,
                        lane=sec_lane,
                        duration_ms=simul_notes[1].duration_ms,
                        difficulty="Medium"
                    ))

        # -------------------------------------------------------------
        # 3. EASY (~20% das notas, 3 cores: G, R, Y. NUNCA ACORDES!)
        # -------------------------------------------------------------
        last_easy_time = -1000
        for i, t in enumerate(sorted_times):
            if t - last_easy_time < 380:
                continue
            if i % 3 != 0:
                continue
            last_easy_time = t

            simul_notes = notes_by_time[t]
            primary_note = simul_notes[0]

            # No Easy: apenas Verde, Vermelho e Amarelo! Quase nenhum azul, zero laranja!
            if primary_note.lane == top_lane:
                easy_lane = "yellow"
            elif primary_note.lane == "blue":
                easy_lane = "yellow" if i % 2 == 0 else second_lane
            else:
                easy_lane = primary_note.lane

            song.add_note(inst, NoteEvent(
                time_ms=primary_note.time_ms,
                lane=easy_lane,
                duration_ms=max(260, primary_note.duration_ms),
                difficulty="Easy"
            ))


def recalculate_track_difficulties(song: ChartSong, instruments: List[str] = None):
    """
    Recalcula as dificuldades Hard, Medium e Easy para os instrumentos selecionados
    mantendo intactas as notas do Expert.
    """
    if instruments is None:
        instruments = ["guitar", "bass", "drum", "keys"]
    _generate_lower_difficulties(song, instruments)


def generate_missing_instruments_only(
    song: ChartSong,
    instruments: List[str] = None,
    intensity: str = "Rock",
    generate_all_diffs: bool = True
) -> List[str]:
    """
    Gera APENAS os instrumentos que estão vazios (sem notas), preservando 100%
    das trilhas já criadas por fãs ou pelo usuário.
    Retorna a lista dos instrumentos que foram gerados.
    """
    if instruments is None:
        instruments = ["guitar", "bass", "drum", "keys", "pro_guitar", "pro_bass", "pro_keys", "vocals"]

    missing = []
    has_real_lyrics = bool(song.lyrics_raw and song.lyrics_raw.strip())
    for inst in instruments:
        if inst == "vocals":
            if not song.vocal_notes and has_real_lyrics:
                missing.append("vocals")
        else:
            if not getattr(song, f"{inst}_notes", []):
                missing.append(inst)

    if missing:
        auto_generate_chart(
            song,
            selected_instruments=missing,
            intensity=intensity,
            generate_all_diffs=generate_all_diffs,
            clear_existing=False
        )

    # Para qualquer trilha existente que só tenha Expert, recalcula Hard/Medium/Easy
    if generate_all_diffs:
        for inst in ["guitar", "bass", "drum", "keys"]:
            notes = getattr(song, f"{inst}_notes", [])
            has_lower = any(n.difficulty in ["Hard", "Medium", "Easy"] for n in notes)
            if notes and not has_lower:
                _generate_lower_difficulties(song, [inst])

    return missing

