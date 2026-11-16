"""Criação e edição de música para uso pessoal, sem risco de copyright.

Filosofia:
- Gera música **100% original** com síntese procedimental (sem samples comerciais)
- Usa apenas ondas puras (seno, quadrada, triângulo, dente de serra)
- MIDI é sempre livre de copyright (são instruções, não gravações)
- WAV/OGG gerados sinteticamente
- Nunca usa stems, loops ou samples protegidos
- Para uso pessoal - o usuário é responsável pelo uso final

Gera em: MIDI, WAV, JSON (música paramétrica)
"""

from __future__ import annotations

import json
import math
import os
import struct
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from .tools import Tool, ToolContext, ToolError, _bool, _int, _schema, _str, _truncate


NOTE_FREQS = {
    "C": 261.63, "C#": 277.18, "Db": 277.18,
    "D": 293.66, "D#": 311.13, "Eb": 311.13,
    "E": 329.63,
    "F": 349.23, "F#": 369.99, "Gb": 369.99,
    "G": 392.00, "G#": 415.30, "Ab": 415.30,
    "A": 440.00, "A#": 466.16, "Bb": 466.16,
    "B": 493.88,
}


def _note_to_freq(note: str, octave: int = 4) -> float:
    if note in NOTE_FREQS:
        base = NOTE_FREQS[note]
        return base * (2 ** (octave - 4))
    return 440.0


def _resolve(ctx: ToolContext, path: str) -> Path:
    raw = str(path or "").strip()
    if not raw:
        raise ToolError("caminho vazio")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.is_absolute():
        p = ctx.root / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def _generate_tone(freq: float, duration: float, sample_rate: int = 44100, amplitude: float = 0.3, waveform: str = "sine") -> bytes:
    samples = []
    num_samples = int(sample_rate * duration)
    for i in range(num_samples):
        t = i / sample_rate
        if waveform == "sine":
            value = amplitude * math.sin(2 * math.pi * freq * t)
        elif waveform == "square":
            value = amplitude if math.sin(2 * math.pi * freq * t) >= 0 else -amplitude
        elif waveform == "triangle":
            value = amplitude * (2 / math.pi) * math.asin(math.sin(2 * math.pi * freq * t))
        elif waveform == "sawtooth":
            value = amplitude * 2 * (t * freq - math.floor(t * freq + 0.5))
        else:
            value = amplitude * math.sin(2 * math.pi * freq * t)
        # ADSR envelope simples
        attack = 0.01
        decay = 0.1
        sustain = 0.7
        release = 0.2
        if t < attack:
            env = t / attack
        elif t < attack + decay:
            env = 1 - (1 - sustain) * ((t - attack) / decay)
        elif t < duration - release:
            env = sustain
        else:
            env = sustain * (1 - (t - (duration - release)) / release)
        value *= max(0, env)
        samples.append(int(value * 32767))
    
    data = bytearray()
    for s in samples:
        s = max(-32768, min(32767, s))
        data += struct.pack('<h', s)
    return bytes(data)


def create_midi(args: dict[str, Any], ctx: ToolContext) -> str:
    """Cria arquivo MIDI 100% original com notas sintéticas."""
    title = str(args.get("title", "composicao_original"))
    notes = args.get("notes", [
        {"note": "C", "octave": 4, "duration": 0.5, "start": 0},
        {"note": "E", "octave": 4, "duration": 0.5, "start": 0.5},
        {"note": "G", "octave": 4, "duration": 1.0, "start": 1.0},
    ])
    tempo = int(args.get("tempo", 120))
    
    # MIDI simples (formato básico)
    path = _resolve(ctx, args.get("path", f"data/musica/{title.replace(' ', '_')}_{datetime.now():%Y%m%d-%H%M%S}.mid"))
    
    # Cabeçalho MIDI
    midi_data = bytearray()
    midi_data += b'MThd'  # header
    midi_data += struct.pack('>I', 6)  # header length
    midi_data += struct.pack('>H', 0)  # format 0
    midi_data += struct.pack('>H', 1)  # tracks
    midi_data += struct.pack('>H', 480)  # ticks per quarter note
    
    # Track
    track = bytearray()
    # Set tempo
    microseconds_per_beat = int(60000000 / tempo)
    track += b'\x00\xFF\x51\x03'
    track += struct.pack('>I', microseconds_per_beat)[1:4]
    # Program change (piano)
    track += b'\x00\xC0\x00'
    
    # Adicionar notas
    for note_info in notes:
        note_name = note_info.get("note", "C")
        octave = int(note_info.get("octave", 4))
        duration = float(note_info.get("duration", 0.5))
        start = float(note_info.get("start", 0))
        
        # Calcular pitch MIDI
        note_map = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}
        pitch = 12 * (octave + 1) + note_map.get(note_name, 0)
        
        ticks_start = int(start * 480 * 4 / (60/tempo))
        ticks_dur = int(duration * 480 * 4 / (60/tempo))
        
        # Note on
        track += struct.pack('>BH', 0, 0x90) if ticks_start == 0 else struct.pack('>BH', ticks_start & 0x7F | 0x80 if ticks_start >= 128 else ticks_start, 0x90)
        track += bytes([pitch & 0x7F, 0x7F])
        # Note off
        track += struct.pack('>BH', ticks_dur & 0x7F | 0x80 if ticks_dur >= 128 else ticks_dur, 0x80)
        track += bytes([pitch & 0x7F, 0x00])
    
    track += b'\x00\xFF\x2F\x00'  # end of track
    midi_data += b'MTrk'
    midi_data += struct.pack('>I', len(track))
    midi_data += track
    
    path.write_bytes(bytes(midi_data))
    return f"MIDI original criado: {path} ({len(notes)} notas, {tempo} BPM). 100% sintético, sem samples protegidos."


def create_wav_synth(args: dict[str, Any], ctx: ToolContext) -> str:
    """Cria WAV 100% sintético com ondas puras."""
    title = str(args.get("title", "sintese_original"))
    notes = args.get("notes", [
        {"note": "C", "octave": 4, "duration": 0.5},
        {"note": "E", "octave": 4, "duration": 0.5},
        {"note": "G", "octave": 4, "duration": 1.0},
    ])
    waveform = str(args.get("waveform", "sine"))
    sample_rate = int(args.get("sample_rate", 44100))
    
    path = _resolve(ctx, args.get("path", f"data/musica/{title.replace(' ', '_')}_{datetime.now():%Y%m%d-%H%M%S}.wav"))
    
    all_audio = bytearray()
    current_time = 0.0
    
    for note_info in notes:
        note_name = note_info.get("note", "C")
        octave = int(note_info.get("octave", 4))
        duration = float(note_info.get("duration", 0.5))
        freq = _note_to_freq(note_name, octave)
        tone = _generate_tone(freq, duration, sample_rate, 0.3, waveform)
        all_audio += tone
    
    # Escrever WAV
    with wave.open(str(path), 'wb') as wav_file:
        wav_file.setnchannels(1)  # mono
        wav_file.setsampwidth(2)  # 16-bit
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(bytes(all_audio))
    
    duration_total = len(all_audio) / (sample_rate * 2)
    return f"WAV sintético criado: {path} ({duration_total:.2f}s, {waveform}, mono 16-bit). 100% gerado por síntese, sem samples."


def create_music_pattern(args: dict[str, Any], ctx: ToolContext) -> str:
    """Cria padrão musical original (melodia + harmonia) 100% sintético."""
    style = str(args.get("style", "melodico"))
    key = str(args.get("key", "C"))
    scale_type = str(args.get("scale", "major"))
    tempo = int(args.get("tempo", 120))
    duration_bars = int(args.get("bars", 4))
    
    scales = {
        "major": ["C", "D", "E", "F", "G", "A", "B"],
        "minor": ["A", "B", "C", "D", "E", "F", "G"],
        "pentatonic": ["C", "D", "E", "G", "A"],
    }
    
    scale = scales.get(scale_type, scales["major"])
    notes = []
    start = 0.0
    for bar in range(duration_bars):
        for beat in range(4):
            note = scale[(bar * 2 + beat) % len(scale)]
            notes.append({"note": note, "octave": 4 + bar % 2, "duration": 0.25, "start": start})
            start += 0.25
    
    path_midi = _resolve(ctx, args.get("path", f"data/musica/padrao_{style}_{datetime.now():%Y%m%d-%H%M%S}.mid"))
    
    midi_data = bytearray()
    midi_data += b'MThd'
    midi_data += struct.pack('>I', 6)
    midi_data += struct.pack('>H', 0)
    midi_data += struct.pack('>H', 1)
    midi_data += struct.pack('>H', 480)
    
    track = bytearray()
    microseconds_per_beat = int(60000000 / tempo)
    track += b'\x00\xFF\x51\x03'
    track += struct.pack('>I', microseconds_per_beat)[1:4]
    track += b'\x00\xC0\x00'
    
    note_map = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    for note_info in notes:
        note_name = note_info["note"]
        octave = note_info["octave"]
        duration = note_info["duration"]
        start = note_info["start"]
        pitch = 12 * (octave + 1) + note_map.get(note_name, 0)
        ticks_dur = int(duration * 480 * 4 / (60/tempo))
        track += struct.pack('>BH', 0x80 if start >= 0 else 0, 0x90)
        track += bytes([pitch & 0x7F, 0x7F])
        track += struct.pack('>BH', ticks_dur & 0x7F | 0x80 if ticks_dur >= 128 else ticks_dur, 0x80)
        track += bytes([pitch & 0x7F, 0x00])
    
    track += b'\x00\xFF\x2F\x00'
    midi_data += b'MTrk'
    midi_data += struct.pack('>I', len(track))
    midi_data += track
    
    path_midi.write_bytes(bytes(midi_data))
    
    # Salvar também como JSON
    path_json = path_midi.with_suffix('.json')
    path_json.write_text(json.dumps({"title": f"padrão_{style}", "key": key, "scale": scale_type, "tempo": tempo, "notes": notes}, ensure_ascii=False, indent=2), encoding='utf-8')
    
    return f"Padrão musical original criado:\n- MIDI: {path_midi}\n- JSON: {path_json}\nTom: {key} {scale_type}, {tempo} BPM, {duration_bars} compassos. 100% original, sem copyright."


def build_music_tools() -> list[Tool]:
    return [
        Tool(
            "create_midi",
            "Cria arquivo MIDI 100% original com notas sintéticas. Sem samples, sem loops protegidos.",
            _schema({
                "title": _str("título da composição"),
                "notes": {"type": "array", "description": "lista de notas {note, octave, duration, start}"},
                "tempo": _int("BPM", 120),
                "path": _str("caminho do arquivo"),
            }, ["title"]),
            create_midi,
            group="música",
        ),
        Tool(
            "create_wav_synth",
            "Cria arquivo WAV 100% sintético com ondas puras (sine/square/triangle/sawtooth). Sem samples.",
            _schema({
                "title": _str("título"),
                "notes": {"type": "array", "description": "lista de notas"},
                "waveform": {"type": "string", "enum": ["sine", "square", "triangle", "sawtooth"], "default": "sine"},
                "sample_rate": _int("taxa de amostragem", 44100),
                "path": _str("caminho"),
            }, ["title"]),
            create_wav_synth,
            group="música",
        ),
        Tool(
            "create_music_pattern",
            "Gera padrão musical original por algoritmo (melodia harmônica) em MIDI + JSON.",
            _schema({
                "style": {"type": "string", "enum": ["melodico", "ritmico", "ambient"], "default": "melodico"},
                "key": _str("tonalidade"),
                "scale": {"type": "string", "enum": ["major", "minor", "pentatonic"], "default": "major"},
                "tempo": _int("BPM", 120),
                "bars": _int("compassos", 4),
                "path": _str("caminho"),
            }, ["style"]),
            create_music_pattern,
            group="música",
        ),
    ]
