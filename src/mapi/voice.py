"""Voz: wake word, STT e TTS. Tudo opcional — sem as libs, cai para texto."""

from __future__ import annotations

import os
import re
import tempfile
import wave
from difflib import SequenceMatcher
from pathlib import Path

from .agent import Agent


_GPU_LIBRARY = re.compile(r"cublas|cudnn|cuda|library .* (?:not found|cannot be loaded)", re.IGNORECASE)


def _whisper_device() -> str:
    """"auto" se a DLL de CUDA que o CTranslate2 usa carrega neste Windows; senão, CPU de saída.

    Evita carregar o modelo na GPU, falhar na primeira frase e carregar de novo na CPU.
    """
    if os.name != "nt":
        return "auto"
    try:
        import ctypes

        ctypes.WinDLL("cublas64_12.dll")
        return "auto"
    except OSError:
        return "cpu"


def _optional(module: str):
    try:
        return __import__(module)
    except Exception:  # noqa: BLE001
        return None


def voice_status() -> dict[str, bool]:
    transformers = False
    try:
        import transformers  # noqa: F401

        transformers = True
    except Exception:  # noqa: BLE001
        transformers = False
    return {
        "sounddevice": _optional("sounddevice") is not None,
        "numpy": _optional("numpy") is not None,
        "faster_whisper": _optional("faster_whisper") is not None,
        "pyttsx3": _optional("pyttsx3") is not None,
        "tts_mms": transformers and _optional("torch") is not None,
    }


class Speaker:
    def __init__(self, cfg):
        self.cfg = cfg
        self.enabled = bool(cfg.voice.get("enabled", True))

    def say(self, text: str) -> None:
        if not text:
            return
        if not self.enabled:
            print(f"🔊 {text}")
            return
        from .tts import speak

        if speak(text, dict(self.cfg.voice)):
            return
        print(f"🔊 {text}")


class Listener:
    def __init__(self, cfg):
        self.cfg = cfg
        self.model = None
        self.device = _whisper_device()

    def _ensure_model(self):
        if self.model is not None:
            return
        faster_whisper = _optional("faster_whisper")
        if faster_whisper is None:
            raise RuntimeError("faster-whisper não instalado (pip install faster-whisper)")
        from . import offline

        size = self.cfg.voice.get("stt_model", "small")
        online = offline.is_online(self.cfg)
        if not online and not offline.model_cached(offline.whisper_repo(size)):
            raise RuntimeError(
                f"sem internet e o modelo de voz '{size}' ainda não está neste PC; "
                "com rede, rode uma vez: infinite --prepare-offline"
            )
        # Sem rede, o Whisper carrega só o que já foi baixado, sem tentar conferir na internet.
        self.model = faster_whisper.WhisperModel(
            size, device=self.device, compute_type="int8", local_files_only=not online
        )

    def _run(self, samples) -> str:
        self._ensure_model()
        segments, _info = self.model.transcribe(samples, language=_stt_language(self.cfg), vad_filter=True)
        return " ".join(segment.text.strip() for segment in segments).strip()

    def transcribe(self, path: Path) -> str:
        samples = _read_wav(Path(path))
        try:
            return self._run(samples)
        except RuntimeError as exc:
            # GPU sem as DLLs de CUDA que o CTranslate2 pede (cublas/cudnn): o Whisper segue na CPU.
            if self.device == "cpu" or not _GPU_LIBRARY.search(str(exc)):
                raise
            print(f"⚠️  Whisper sem GPU ({exc}); usando a CPU.")
            self.device = "cpu"
            self.model = None
            return self._run(samples)


def record(cfg) -> Path | None:
    """Grava até detectar silêncio. Devolve None se ninguém falou."""
    sd = _optional("sounddevice")
    np = _optional("numpy")
    if sd is None or np is None:
        raise RuntimeError("sounddevice e numpy são necessários para voz")

    rate = 16_000
    block_ms = 30
    block_size = int(rate * block_ms / 1000)
    max_blocks = int(float(cfg.voice.get("listen_seconds", 6)) * 1000 / block_ms)
    silence_needed = float(cfg.voice.get("silence_ms", 800))
    threshold = 0.015

    frames = []
    started = False
    silent_ms = 0.0
    with sd.InputStream(samplerate=rate, channels=1, dtype="int16") as stream:
        for _ in range(max_blocks):
            block, _overflow = stream.read(block_size)
            frames.append(block.copy())
            amplitude = float(np.abs(block).mean()) / 32768.0
            if amplitude > threshold:
                started = True
                silent_ms = 0.0
            elif started:
                silent_ms += block_ms
                if silent_ms >= silence_needed:
                    break

    if not started or not frames:
        return None

    return _write_wav(np.concatenate(frames).tobytes(), rate)


def _write_wav(pcm: bytes, rate: int) -> Path:
    """PCM 16 bits mono → .wav temporário (o sounddevice não grava arquivo)."""
    handle, name = tempfile.mkstemp(prefix="infinite-voice-", suffix=".wav")
    os.close(handle)
    with wave.open(name, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return Path(name)


def _read_wav(path: Path, rate: int = 16_000):
    """Amostras mono em float32 a 16 kHz, como o Whisper espera.

    Lido aqui com `wave` para não depender do decodificador de áudio do
    faster-whisper (o PyAV), cuja API muda entre versões.
    """
    import numpy as np

    with wave.open(str(path), "rb") as source:
        channels, width, source_rate = source.getnchannels(), source.getsampwidth(), source.getframerate()
        raw = source.readframes(source.getnframes())
    if width != 2:
        raise RuntimeError(f"áudio com {8 * width} bits; esperado PCM de 16 bits")
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if source_rate != rate and len(samples):
        target = np.linspace(0, len(samples) - 1, int(len(samples) * rate / source_rate))
        samples = np.interp(target, np.arange(len(samples)), samples).astype(np.float32)
    return samples


def _stt_language(cfg) -> str:
    """O Whisper quer o código curto: "pt-BR" → "pt"."""
    return str(cfg.voice.get("language") or "pt").replace("_", "-").split("-")[0].lower() or "pt"


_WAKE_SIMILARITY = 0.72


def _fuzzy_command(text: str, words: list[str]) -> str | None:
    """O Whisper erra nome próprio ("Infanita"): aceita algo bem parecido no começo da fala.

    Só as duas primeiras palavras contam, para uma palavra parecida no meio de
    uma conversa alheia não acordar o Infinite.
    """
    from .intents import fold

    targets = [fold(word.strip()) for word in words if len(word.strip()) >= 5]
    for match in list(re.finditer(r"[^\W\d_]+", text))[:2]:
        token = fold(match.group(0))
        if len(token) >= 5 and any(
            SequenceMatcher(None, token, target).ratio() >= _WAKE_SIMILARITY for target in targets
        ):
            return text[match.end():].lstrip(" ,.:;!?-—")
    return None


def _extract_command(text: str, wake: str | list[str]) -> str | None:
    words = [wake] if isinstance(wake, str) else list(wake)
    lowered = text.lower()
    best: tuple[int, str] | None = None
    for word in words:
        word = word.strip()
        if not word:
            continue
        index = lowered.find(word.lower())
        if index != -1 and (
            best is None or index < best[0] or (index == best[0] and len(word) > len(best[1]))
        ):
            best = (index, word)
    if best is None:
        return _fuzzy_command(text, words)
    index, word = best
    return text[index + len(word):].lstrip(" ,.:;!?-—")


def _wake_words(cfg) -> list[str]:
    primary = str(cfg.voice.get("wake_word", "infinite")).strip()
    extra = cfg.voice.get("wake_words", []) or []
    words = {primary, *(str(item).strip() for item in extra)}
    return sorted((word for word in words if word), key=len, reverse=True)


def run_voice(agent: Agent, cfg) -> None:
    """Loop de voz: escuta, verifica a wake word, responde falando."""
    status = voice_status()
    missing = [name for name, ok in status.items() if not ok]
    if missing:
        print(f"⚠️  Voz parcial: faltam {', '.join(missing)}. Veja `pip install -e .[voice]`.")

    speaker = Speaker(cfg)
    listener = Listener(cfg)
    wake = _wake_words(cfg)
    name = cfg.identity.get("name", "Infinite")
    print(f"🎙️  {name} ouvindo. Diga \"{wake[0]}, ...\" (Ctrl+C para sair).")

    while True:
        try:
            path = record(cfg)
            if path is None:
                continue
            text = listener.transcribe(path)
            path.unlink(missing_ok=True)
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️  erro de áudio: {exc}")
            continue

        if not text:
            continue
        print(f"você: {text}")

        command = _extract_command(text, wake)
        if command is None:
            continue
        if not command:
            speaker.say("Sim?")
            path = record(cfg)
            if path is None:
                continue
            command = listener.transcribe(path)
            path.unlink(missing_ok=True)
            print(f"você: {command}")
        if not command:
            continue
        if command.strip().lower() in {"sair", "encerrar", "desliga", "boa noite"}:
            speaker.say("Até logo.")
            return

        answer = agent.run(command)
        print(f"{name}: {answer}\n")
        speaker.say(answer)
