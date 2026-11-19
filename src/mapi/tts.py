"""Voz falada do Infinite: grave, um pouco mais grossa e suave.

O caráter (pt-BR, oratória grave, sem gritar) veio de um short de referência.
Não clona a pessoa do vídeo: a síntese é deste PC (MMS local ou SAPI) e depois
o áudio é abaixado e suavizado aqui.

Perfis (`tts_voice`): "padrao" e "profunda". A "profunda" é um estilo, não a
voz de alguém: mais grave, mais pausada, com mais corpo nos graves e menos
brilho. Nenhum perfil é treinado com gravação de pessoa real.
"""

from __future__ import annotations

import re
import tempfile
import wave
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "facebook/mms-tts-por"
DEFAULT_PITCH = -3
DEFAULT_RATE = 158
DEFAULT_LOWPASS = 5200

# Valores de cada perfil; uma chave escrita no [voice] do mapi.toml vence o perfil.
VOICE_PROFILES: dict[str, dict[str, float]] = {
    "padrao": {
        "tts_pitch": DEFAULT_PITCH, "tts_slower": 1.06, "tts_lowpass_hz": DEFAULT_LOWPASS,
        "tts_warmth_db": 0.0, "tts_speaking_rate": 1.0, "tts_noise_scale": 0.667,
    },
    "profunda": {
        # grave e ressonante, calma, sem pressa nem chiado
        "tts_pitch": -5, "tts_slower": 1.04, "tts_lowpass_hz": 4300,
        "tts_warmth_db": 5.0, "tts_speaking_rate": 0.88, "tts_noise_scale": 0.45,
    },
}


def voice_settings(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Junta o perfil escolhido com o que estiver escrito no [voice]."""
    cfg = dict(cfg or {})
    name = str(cfg.get("tts_voice") or "padrao").lower().replace("ã", "a")
    merged: dict[str, Any] = dict(VOICE_PROFILES.get(name, VOICE_PROFILES["padrao"]))
    merged.update(cfg)
    return merged


def _optional(module: str):
    try:
        return __import__(module)
    except Exception:  # noqa: BLE001
        return None


def strip_speech(text: str) -> str:
    """Tira marcação e caminhos para a fala não soletrar lixo."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[*_#>\-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:800]


def deepen(samples, sample_rate: int, semitones: float, slower: float = 1.06):
    """Abaixa o tom e alonga um pouco — mais grosso e menos apressado."""
    np = _optional("numpy")
    if np is None or samples is None or len(samples) < 32:
        return samples, sample_rate
    wave = np.asarray(samples, dtype=np.float32).reshape(-1)
    stretch = (2.0 ** (-float(semitones) / 12.0)) * max(1.0, float(slower))
    new_len = max(32, int(round(len(wave) * stretch)))
    source = np.linspace(0.0, 1.0, num=len(wave), endpoint=False)
    target = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    return np.interp(target, source, wave).astype(np.float32), sample_rate


def lowpass(samples, sample_rate: int, cutoff_hz: float):
    """Corta o brilho alto para a voz ficar mais suave."""
    np = _optional("numpy")
    if np is None or samples is None or len(samples) < 64 or cutoff_hz <= 0:
        return samples
    wave = np.asarray(samples, dtype=np.float32).reshape(-1)
    spectrum = np.fft.rfft(wave)
    freqs = np.fft.rfftfreq(len(wave), d=1.0 / float(sample_rate))
    soft = float(cutoff_hz) * 0.72
    atten = np.ones_like(spectrum, dtype=np.float32)
    atten[freqs >= cutoff_hz] = 0.12
    mid = (freqs >= soft) & (freqs < cutoff_hz)
    if np.any(mid):
        atten[mid] = 0.12 + 0.88 * (1.0 - (freqs[mid] - soft) / max(cutoff_hz - soft, 1.0))
    shaped = np.fft.irfft(spectrum * atten, n=len(wave)).astype(np.float32)
    peak = float(np.max(np.abs(shaped))) or 1.0
    return (shaped / peak) * 0.72


def warmth(samples, sample_rate: int, gain_db: float, corner_hz: float = 320.0):
    """Reforça os graves (80–320 Hz) para a voz ter corpo, sem embolar o sub-grave."""
    np = _optional("numpy")
    if np is None or samples is None or len(samples) < 64 or gain_db <= 0:
        return samples
    wave = np.asarray(samples, dtype=np.float32).reshape(-1)
    spectrum = np.fft.rfft(wave)
    freqs = np.fft.rfftfreq(len(wave), d=1.0 / float(sample_rate))
    boost = 10.0 ** (float(gain_db) / 20.0)
    gain = np.ones_like(freqs, dtype=np.float32)
    body = (freqs >= 80.0) & (freqs <= corner_hz)
    gain[body] = boost
    fade = (freqs > corner_hz) & (freqs < corner_hz * 2.0)
    gain[fade] = boost - (boost - 1.0) * (freqs[fade] - corner_hz) / corner_hz
    rumble = freqs < 60.0  # corta o ronco que o abaixamento de tom traz
    gain[rumble] = 0.3
    shaped = np.fft.irfft(spectrum * gain, n=len(wave)).astype(np.float32)
    peak = float(np.max(np.abs(shaped))) or 1.0
    return (shaped / peak) * 0.72


def shape(
    samples,
    sample_rate: int,
    semitones: float = DEFAULT_PITCH,
    cutoff_hz: float = DEFAULT_LOWPASS,
    slower: float = 1.06,
    warmth_db: float = 0.0,
):
    deep, rate = deepen(samples, sample_rate, semitones, slower)
    warm = warmth(deep, rate, warmth_db)
    return lowpass(warm, rate, cutoff_hz), rate


def _read_wav(path: Path):
    np = _optional("numpy")
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if np is None:
        return None, rate
    if width == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
        data = (data - 128.0) / 128.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _write_wav(path: Path, samples, sample_rate: int) -> None:
    np = _optional("numpy")
    wave_data = np.asarray(samples, dtype=np.float32).reshape(-1)
    clipped = np.clip(wave_data, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16).tobytes()
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm)


def _play(path: Path) -> bool:
    sd = _optional("sounddevice")
    if sd is not None:
        samples, rate = _read_wav(path)
        if samples is not None:
            sd.play(samples, rate)
            sd.wait()
            return True
    try:
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME)
        return True
    except Exception:  # noqa: BLE001
        return False


def _mms_cached(model_id: str) -> bool:
    slug = "models--" + model_id.replace("/", "--")
    return (Path.home() / ".cache" / "huggingface" / "hub" / slug).exists()


def _mms(text: str, cfg: dict[str, Any]):
    torch = _optional("torch")
    try:
        from transformers import AutoTokenizer, VitsModel
    except Exception:  # noqa: BLE001
        return None, 0
    if torch is None:
        return None, 0
    model_id = str(cfg.get("tts_model") or DEFAULT_MODEL)
    # O modelo já está neste PC (`_mms_cached`): carrega sem conferir nada na internet.
    local = _mms_cached(model_id)
    tokenizer = AutoTokenizer.from_pretrained(model_id, local_files_only=local)
    model = VitsModel.from_pretrained(model_id, local_files_only=local)
    # Ritmo e variação vêm do perfil de voz (mais devagar e estável na "profunda").
    model.speaking_rate = float(cfg.get("tts_speaking_rate", 1.0))
    model.noise_scale = float(cfg.get("tts_noise_scale", 0.667))
    torch.manual_seed(7)  # a mesma frase sai sempre igual
    inputs = tokenizer(text, return_tensors="pt")
    with torch.no_grad():
        wav = model(**inputs).waveform
    samples = wav.squeeze().detach().cpu().float().numpy()
    rate = int(getattr(model.config, "sampling_rate", 16000) or 16000)
    return samples, rate


def _sapi(text: str, cfg: dict[str, Any], path: Path) -> bool:
    pyttsx3 = _optional("pyttsx3")
    if pyttsx3 is None:
        return False
    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", int(cfg.get("tts_rate", DEFAULT_RATE)))
        engine.setProperty("volume", 0.9)
        chosen = None
        for voice in engine.getProperty("voices"):
            blob = f"{voice.id} {voice.name}".lower()
            if "pt" in blob or "portugu" in blob:
                chosen = voice.id
                if "male" in blob or "daniel" in blob or "helio" in blob or "felipe" in blob:
                    break
        if chosen:
            engine.setProperty("voice", chosen)
        engine.save_to_file(text, str(path))
        engine.runAndWait()
        engine.stop()
        return path.is_file() and path.stat().st_size > 44
    except Exception:  # noqa: BLE001
        return False


def synthesize(text: str, cfg: dict[str, Any] | None = None) -> Path | None:
    cfg = voice_settings(cfg)
    spoken = strip_speech(text)
    if not spoken:
        return None
    backend = str(cfg.get("tts_backend") or "auto").lower()
    samples = None
    rate = 16000
    model_id = str(cfg.get("tts_model") or DEFAULT_MODEL)
    use_mms = backend == "mms" or (backend == "auto" and _mms_cached(model_id))
    if use_mms:
        try:
            samples, rate = _mms(spoken, cfg)
        except Exception:  # noqa: BLE001 — cai no SAPI
            samples = None
    handle = tempfile.NamedTemporaryFile(prefix="infinite-tts-", suffix=".wav", delete=False)
    handle.close()
    path = Path(handle.name)
    if samples is None:
        if backend == "mms":
            path.unlink(missing_ok=True)
            return None
        if not _sapi(spoken, cfg, path):
            path.unlink(missing_ok=True)
            return None
        samples, rate = _read_wav(path)
        if samples is None:
            return path
    shaped, rate = shape(
        samples,
        rate,
        semitones=float(cfg.get("tts_pitch", DEFAULT_PITCH)),
        cutoff_hz=float(cfg.get("tts_lowpass_hz", DEFAULT_LOWPASS)),
        slower=float(cfg.get("tts_slower", 1.06)),
        warmth_db=float(cfg.get("tts_warmth_db", 0.0)),
    )
    _write_wav(path, shaped, rate)
    return path


def list_voices(cfg: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Vozes deste PC (SAPI/pyttsx3) + a voz Infinite. Sem clone, sem ElevenLabs."""
    cfg = dict(cfg or {})
    found: list[dict[str, str]] = [
        {
            "id": "infinite",
            "name": "Infinite",
            "language": "Portuguese",
            "gender": "",
            "engine": str(cfg.get("tts_backend") or "auto"),
            "type": "private",
        }
    ]
    pyttsx3 = _optional("pyttsx3")
    if pyttsx3 is None:
        return found
    try:
        engine = pyttsx3.init()
        for voice in engine.getProperty("voices") or []:
            blob = f"{getattr(voice, 'id', '')} {getattr(voice, 'name', '')}".lower()
            langs = getattr(voice, "languages", None) or []
            language = "Portuguese" if ("pt" in blob or "portugu" in blob) else "English" if "en" in blob else ""
            if langs and not language:
                language = str(langs[0])
            gender = "male" if any(token in blob for token in ("male", "daniel", "david", "helio", "felipe", "mark")) else ""
            if not gender and any(token in blob for token in ("female", "maria", "zira", "helena", "sabina")):
                gender = "female"
            found.append(
                {
                    "id": str(getattr(voice, "id", "") or getattr(voice, "name", "")),
                    "name": str(getattr(voice, "name", "") or getattr(voice, "id", "")),
                    "language": language,
                    "gender": gender,
                    "engine": "sapi",
                    "type": "public",
                }
            )
        engine.stop()
    except Exception:  # noqa: BLE001
        pass
    return found


def speak(text: str, cfg: dict[str, Any] | None = None) -> bool:
    path = synthesize(text, cfg)
    if path is None:
        return False
    try:
        return _play(path)
    finally:
        path.unlink(missing_ok=True)
