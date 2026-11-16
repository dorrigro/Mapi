"""Impressão vocal local, leve e opcional.

Não é biometria de segurança. O objetivo é escolher o perfil provável numa casa
com poucas pessoas: extrai estatísticas de timbre (mel/MFCC) de alguns segundos
de fala e compara com o que foi cadastrado. Vozes parecidas podem confundir; por
isso ações perigosas nunca dependem só disso.

Depende de `numpy` (extra de voz). Sem ele, `cosine` ainda funciona para testes e
as funções de áudio explicam o que falta instalar.
"""

from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Any

SAMPLE_RATE = 16_000
FRAME_MS = 25
HOP_MS = 10
N_MELS = 26
N_MFCC = 13


def _np():
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - depende do ambiente
        raise RuntimeError(
            "numpy é necessário para identificar voz: pip install numpy"
        ) from exc
    return np


def cosine(a: list[float] | Any, b: list[float] | Any) -> float:
    """Similaridade de cosseno com fallback em Python puro."""
    if a is None or b is None or len(a) != len(b) or not len(a):
        return -1.0
    dot = norm_a = norm_b = 0.0
    for left, right in zip(a, b):
        x = float(left)
        y = float(right)
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a <= 0 or norm_b <= 0:
        return -1.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def _mel_filters(np, n_fft: int, rate: int, n_mels: int = N_MELS):
    def hz_to_mel(hz):
        return 2595.0 * np.log10(1.0 + np.asarray(hz) / 700.0)

    def mel_to_hz(mel):
        return 700.0 * (10.0 ** (np.asarray(mel) / 2595.0) - 1.0)

    low = hz_to_mel(80.0)
    high = hz_to_mel(rate / 2.0)
    points = mel_to_hz(np.linspace(low, high, n_mels + 2))
    bins = np.floor((n_fft + 1) * points / rate).astype(int)
    filters = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for index in range(n_mels):
        start, center, end = bins[index], bins[index + 1], bins[index + 2]
        if center <= start:
            center = start + 1
        if end <= center:
            end = center + 1
        for k in range(start, min(center, filters.shape[1])):
            filters[index, k] = (k - start) / max(1, center - start)
        for k in range(center, min(end, filters.shape[1])):
            filters[index, k] = (end - k) / max(1, end - center)
    return filters


def _dct_matrix(np, n_in: int, n_out: int):
    matrix = np.zeros((n_out, n_in), dtype=np.float32)
    for k in range(n_out):
        scale = math.sqrt(1.0 / n_in) if k == 0 else math.sqrt(2.0 / n_in)
        for n in range(n_in):
            matrix[k, n] = scale * math.cos(math.pi * k * (2 * n + 1) / (2 * n_in))
    return matrix


def embed_array(samples: Any, rate: int = SAMPLE_RATE) -> list[float]:
    """Converte áudio mono (float ou int16) num vetor normalizado."""
    np = _np()
    audio = np.asarray(samples)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if audio.size < rate * 0.2:
        raise ValueError("áudio curto demais para cadastrar/identificar voz")
    audio = audio.astype(np.float32)
    peak = float(np.max(np.abs(audio)) or 0.0)
    if peak > 1.5:
        audio /= 32768.0
    elif peak > 0:
        audio /= max(1.0, peak)
    if rate != SAMPLE_RATE:
        # Reamostragem linear simples: suficiente para timbre, não para música.
        target = int(audio.size * SAMPLE_RATE / rate)
        if target < 100:
            raise ValueError("áudio curto demais após reamostragem")
        audio = np.interp(
            np.linspace(0, audio.size - 1, target, dtype=np.float32),
            np.arange(audio.size, dtype=np.float32),
            audio,
        ).astype(np.float32)
    audio = np.append(audio[0], audio[1:] - 0.97 * audio[:-1])

    frame = max(16, int(SAMPLE_RATE * FRAME_MS / 1000))
    hop = max(1, int(SAMPLE_RATE * HOP_MS / 1000))
    if audio.size < frame:
        raise ValueError("áudio curto demais")
    count = 1 + (audio.size - frame) // hop
    if count > 4000:
        stride = max(1, count // 4000)
        starts = np.arange(0, count, stride)[:4000] * hop
    else:
        starts = np.arange(count) * hop
    window = np.hamming(frame).astype(np.float32)
    frames = np.stack([audio[start:start + frame] * window for start in starts])
    spectrum = np.abs(np.fft.rfft(frames, n=512, axis=1)) ** 2
    mel = spectrum @ _mel_filters(np, 512, SAMPLE_RATE).T
    logmel = np.log(mel + 1e-8)
    mfcc = logmel @ _dct_matrix(np, N_MELS, N_MFCC).T

    # Estatísticas ao longo do tempo + medidas espectrais simples.
    mfcc_mean = mfcc.mean(axis=0)
    mfcc_std = mfcc.std(axis=0)
    logmel_mean = logmel.mean(axis=0)
    freqs = np.linspace(0, SAMPLE_RATE / 2, spectrum.shape[1])
    energy = spectrum.sum(axis=1) + 1e-9
    centroid = (spectrum * freqs).sum(axis=1) / energy
    rolloff = np.array(
        [
            freqs[min(len(freqs) - 1, int(np.searchsorted(np.cumsum(row), 0.85 * row.sum())))]
            for row in spectrum
        ],
        dtype=np.float32,
    )
    zcr = (np.diff(np.signbit(frames), axis=1)).mean(axis=1)
    extras = np.array(
        [
            centroid.mean() / (SAMPLE_RATE / 2),
            centroid.std() / (SAMPLE_RATE / 2),
            rolloff.mean() / (SAMPLE_RATE / 2),
            rolloff.std() / (SAMPLE_RATE / 2),
            zcr.mean(),
            zcr.std(),
        ],
        dtype=np.float32,
    )
    vector = np.concatenate([mfcc_mean, mfcc_std, logmel_mean, extras]).astype(np.float32)
    vector -= vector.mean()
    norm = float(np.linalg.norm(vector))
    if norm <= 0:
        raise ValueError("não foi possível extrair características de voz")
    return [round(float(value), 6) for value in (vector / norm)]


def embed_wav(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    np = _np()
    if width == 2:
        samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        samples = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        samples = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"profundidade de WAV não suportada: {width * 8} bits")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return embed_array(samples, rate)


def embed_file(path: Path) -> list[float] | None:
    """Tenta WAV direto; para webm/opus usa o decodificador do faster-whisper."""
    path = Path(path)
    if path.suffix.lower() == ".wav":
        try:
            return embed_wav(path)
        except (wave.Error, ValueError, EOFError):
            return None
    try:
        from faster_whisper import decode_audio

        samples = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
        return embed_array(samples, SAMPLE_RATE)
    except Exception:  # noqa: BLE001 - codec ausente não deve derrubar o agente
        return None
