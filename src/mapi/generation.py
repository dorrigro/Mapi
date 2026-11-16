"""Geração local de imagens e vídeos, dentro do processo do Infinite.

Não usa chave de API, conta, serviço pago nem programa externo:

* **diffusers** (Apache-2.0) + PyTorch — imagem (`AutoPipelineForText2Image`) e
  vídeo (`DiffusionPipeline` de texto para vídeo), na GPU quando houver.
* **arte procedural SVG** — sempre disponível, explicitamente marcada como não
  sendo IA, para cartazes e diagramas sem fingir que gerou uma foto.

O MP4 é codificado com PyAV (FFmpeg embutido no pacote); sem ele, sai GIF.
Os pesos dos modelos têm licenças próprias (em geral gratuitas, algumas com
condições); leia a licença do modelo que você usar.
"""

from __future__ import annotations

import html
import os
import random
import re
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .tools import Tool, ToolContext, ToolError, _bool, _int, _schema, _str, _truncate

DEFAULT_NEGATIVE = (
    "baixa qualidade, borrado, distorcido, texto ilegível, marca d'água, "
    "anatomia incorreta, artefatos"
)
DEFAULT_IMAGE_MODEL = "stabilityai/sd-turbo"
DEFAULT_VIDEO_MODEL = "Wan-AI/Wan2.1-T2V-1.3B-Diffusers"

# Pipelines ficam na RAM depois do primeiro uso (ideia de grafo carregado, código nosso).
_PIPE_LOCK = threading.Lock()
_PIPES: dict[tuple, Any] = {}


def reset_pipelines() -> None:
    _PIPES.clear()


def _settings(cfg) -> dict[str, Any]:
    return dict(getattr(cfg, "generation", {}) or {})


def _output_dir(cfg, kind: str) -> Path:
    raw = _settings(cfg).get("output_dir")
    if raw:
        base = Path(raw)
        if not base.is_absolute():
            base = Path(cfg.data_dir) / base
    else:
        base = Path(cfg.data_dir) / "geracoes"
    directory = base / kind
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _safe_name(value: str, fallback: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value or "")).strip("-._")
    return value[:80] or fallback


def _diffusers_available() -> bool:
    try:
        import diffusers  # noqa: F401
        import torch  # noqa: F401

        return True
    except ImportError:
        return False


def _device_name() -> str:
    import torch

    return torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU (sem CUDA)"


def generation_status(args: dict[str, Any], ctx: ToolContext) -> str:
    settings = _settings(ctx.config)
    available = _diffusers_available()
    lines = [
        "Geração local dentro do Infinite (sem programa externo nem chave de API):",
        f"- diffusers/torch: {'instalado · ' + _device_name() if available else 'ausente'}",
        f"  modelo de imagem: {settings.get('diffusers_model', DEFAULT_IMAGE_MODEL)}",
        f"  modelo de vídeo: {settings.get('diffusers_video_model', DEFAULT_VIDEO_MODEL)}",
        f"  pipelines em memória: {len(_PIPES)}",
        "- arte procedural SVG: sempre disponível (não é IA)",
    ]
    if not available:
        lines += [
            "",
            "Para gerar imagem e vídeo por IA: pip install -e \".[generation]\".",
            "Para usar a GPU, instale antes o torch com CUDA pelo índice do PyTorch.",
            "Os pesos vêm do Hugging Face no primeiro uso; respeite a licença de cada modelo.",
        ]
    return "\n".join(lines)


def _procedural_svg(prompt: str, width: int, height: int, seed: int, animated: bool) -> str:
    rng = random.Random(seed)
    palette = [
        ("#08111f", "#12355b", "#19d3c5", "#f4b942"),
        ("#120b1f", "#3a1c5c", "#ff6b9d", "#7cf5d0"),
        ("#0d1b12", "#144d3a", "#8ee36b", "#ffd166"),
    ]
    bg, mid, accent, light = palette[seed % len(palette)]
    words = re.findall(r"\S+", prompt.strip())[:26] or ["Infinite"]
    lines = []
    for index in range(0, len(words), 5):
        lines.append(" ".join(words[index:index + 5]))
    shapes = []
    for index in range(9):
        cx = rng.randint(int(width * 0.08), int(width * 0.92))
        cy = rng.randint(int(height * 0.08), int(height * 0.92))
        radius = rng.randint(int(min(width, height) * 0.05), int(min(width, height) * 0.22))
        color = [accent, light, mid][index % 3]
        opacity = round(rng.uniform(0.10, 0.32), 2)
        motion = ""
        if animated:
            dx = rng.randint(-40, 40)
            dy = rng.randint(-30, 30)
            motion = (
                f'<animate attributeName="cx" values="{cx};{cx + dx};{cx}" '
                f'dur="{rng.randint(8, 18)}s" repeatCount="indefinite"/>'
                f'<animate attributeName="cy" values="{cy};{cy + dy};{cy}" '
                f'dur="{rng.randint(9, 20)}s" repeatCount="indefinite"/>'
            )
        shapes.append(
            f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{color}" '
            f'opacity="{opacity}">{motion}</circle>'
        )
    text_lines = "".join(
        f'<text x="{int(width * 0.07)}" y="{int(height * 0.20) + index * int(height * 0.055)}" '
        f'font-family="Segoe UI, Arial, sans-serif" font-size="{max(18, int(min(width, height) * 0.035))}" '
        f'fill="#f7fbff" opacity="0.92">{html.escape(line)}</text>'
        for index, line in enumerate(lines)
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{bg}"/><stop offset="1" stop-color="{mid}"/>
    </linearGradient>
    <filter id="glow"><feGaussianBlur stdDeviation="16" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  </defs>
  <rect width="100%" height="100%" fill="url(#bg)"/>
  <g filter="url(#glow)">{''.join(shapes)}</g>
  <g>{text_lines}</g>
  <text x="{int(width * 0.07)}" y="{int(height * 0.94)}" font-family="Segoe UI, Arial, sans-serif"
        font-size="{max(12, int(min(width, height) * 0.018))}" fill="{accent}" opacity="0.8">
    Infinite · arte procedural local · semente {seed}
  </text>
</svg>
"""


def _save_procedural(prompt: str, width: int, height: int, seed: int, cfg, animated: bool) -> Path:
    suffix = "animacao" if animated else "imagem"
    path = _output_dir(cfg, "videos" if animated else "imagens") / (
        f"procedural-{datetime.now():%Y%m%d-%H%M%S}-{seed}.svg"
    )
    path.write_text(_procedural_svg(prompt, width, height, seed, animated), encoding="utf-8")
    if getattr(sys, "frozen", False):
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass
    return path


def _load_pipe(kind: str, model: str, loader):
    try:
        import torch
    except ImportError as exc:
        raise ToolError('diffusers/torch não instalados (pip install -e ".[generation]")') from exc
    cuda = torch.cuda.is_available()
    key = (kind, model, "cuda" if cuda else "cpu")
    with _PIPE_LOCK:
        pipe = _PIPES.get(key)
        if pipe is None:
            try:
                pipe = loader(
                    model,
                    torch_dtype=torch.float16 if cuda else torch.float32,
                    variant="fp16" if cuda else None,
                )
            except TypeError:
                pipe = loader(model, torch_dtype=torch.bfloat16 if cuda else torch.float32)
            if kind == "video" and cuda:
                pipe.enable_model_cpu_offload()
            elif hasattr(pipe, "to"):
                pipe = pipe.to("cuda" if cuda else "cpu")
            _PIPES[key] = pipe
        return pipe, torch


def _save_diffusers(
    cfg, prompt: str, negative: str, width: int, height: int, steps: int, seed: int, image_path: str | None = None
) -> Path:
    try:
        from diffusers import AutoPipelineForImage2Image, AutoPipelineForText2Image
        from PIL import Image
    except ImportError as exc:
        raise ToolError('diffusers/torch não instalados (pip install -e ".[generation]")') from exc
    model = str(_settings(cfg).get("diffusers_model", DEFAULT_IMAGE_MODEL))
    try:
        if image_path:
            source = Path(image_path).expanduser()
            if not source.is_file():
                raise ToolError(f"imagem de partida não encontrada: {source}")
            picture = Image.open(source).convert("RGB").resize((width, height))
            pipe, torch = _load_pipe("img2img", model, AutoPipelineForImage2Image.from_pretrained)
            extra = {"image": picture, "strength": 0.7}
        else:
            pipe, torch = _load_pipe("txt2img", model, AutoPipelineForText2Image.from_pretrained)
            extra = {"width": width, "height": height}
        device = getattr(pipe, "device", "cpu")
        generator = torch.Generator(device=device if str(device) != "meta" else "cpu").manual_seed(seed)
        image = pipe(
            prompt=prompt,
            negative_prompt=negative or None,
            num_inference_steps=steps,
            guidance_scale=float(_settings(cfg).get("diffusers_guidance", 0.0)),
            generator=generator,
            **extra,
        ).images[0]
        path = _output_dir(cfg, "imagens") / f"diffusers-{datetime.now():%Y%m%d-%H%M%S}-{seed}.png"
        image.save(path)
        return path
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"diffusers falhou ({model}): {type(exc).__name__}: {exc}") from exc


def _as_images(frames: Any) -> list:
    from PIL import Image

    images = []
    for frame in frames:
        if isinstance(frame, Image.Image):
            images.append(frame.convert("RGB"))
            continue
        import numpy as np

        array = np.asarray(frame)
        if array.dtype != np.uint8:
            array = (np.clip(array, 0.0, 1.0) * 255).round().astype(np.uint8)
        images.append(Image.fromarray(array).convert("RGB"))
    return images


def _write_video(frames: Any, path: Path, fps: int) -> Path:
    """MP4 H.264 via PyAV, no mesmo processo; sem PyAV, GIF animado via Pillow."""
    images = _as_images(frames)
    if not images:
        raise ToolError("o modelo não devolveu quadros")
    width, height = images[0].size
    width, height = width - width % 2, height - height % 2
    images = [
        image if image.size == (width, height) else image.crop((0, 0, width, height)) for image in images
    ]
    try:
        import av
    except ImportError:
        av = None
    if av is not None:
        for codec in ("libx264", "mpeg4"):
            try:
                with av.open(str(path), mode="w") as container:
                    stream = container.add_stream(codec, rate=fps)
                    stream.width, stream.height = width, height
                    stream.pix_fmt = "yuv420p"
                    for image in images:
                        for packet in stream.encode(av.VideoFrame.from_image(image)):
                            container.mux(packet)
                    for packet in stream.encode():
                        container.mux(packet)
                return path
            except Exception:  # noqa: BLE001 - tenta o próximo codificador
                path.unlink(missing_ok=True)
    gif = path.with_suffix(".gif")
    images[0].save(gif, save_all=True, append_images=images[1:], duration=max(1, round(1000 / fps)), loop=0)
    return gif


def _save_diffusers_video(
    cfg, prompt: str, negative: str, width: int, height: int, steps: int, seed: int, frames: int, fps: int
) -> Path:
    try:
        import torch
        from diffusers import DiffusionPipeline
    except ImportError as exc:
        raise ToolError('diffusers/torch não instalados (pip install -e ".[generation]")') from exc
    model = str(_settings(cfg).get("diffusers_video_model", DEFAULT_VIDEO_MODEL))
    try:
        pipe, torch = _load_pipe("video", model, DiffusionPipeline.from_pretrained)
        result = pipe(
            prompt=prompt,
            negative_prompt=negative or None,
            width=width,
            height=height,
            num_frames=frames,
            num_inference_steps=steps,
            guidance_scale=float(_settings(cfg).get("diffusers_video_guidance", 5.0)),
            generator=torch.Generator(device="cpu").manual_seed(seed),
            output_type="pil",
        )
        clip = result.frames[0]
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"diffusers falhou no vídeo ({model}): {type(exc).__name__}: {exc}") from exc
    path = _output_dir(cfg, "videos") / f"diffusers-{datetime.now():%Y%m%d-%H%M%S}-{seed}.mp4"
    return _write_video(clip, path, fps)


def _choose_backend(requested: str) -> str:
    requested = (requested or "auto").lower()
    if requested == "auto":
        return "diffusers" if _diffusers_available() else "procedural"
    if requested not in {"diffusers", "procedural"}:
        raise ToolError("backend deve ser auto, diffusers ou procedural")
    return requested


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


def generate_image(args: dict[str, Any], ctx: ToolContext) -> str:
    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        raise ToolError("prompt vazio")
    from .elements import expand_at_mentions

    prompt, bound, at_notes = expand_at_mentions(prompt, ctx.config)
    if bound and not str(args.get("image") or "").strip():
        args = {**args, "image": bound[0]}
    width = max(256, min(int(args.get("width") or _settings(ctx.config).get("width", 1024)), 2048))
    height = max(256, min(int(args.get("height") or _settings(ctx.config).get("height", 1024)), 2048))
    steps = max(1, min(int(args.get("steps") or _settings(ctx.config).get("steps", 24)), 80))
    seed = int(args.get("seed") if args.get("seed") is not None else random.randint(0, 2**32 - 1))
    negative = str(args.get("negative_prompt") or DEFAULT_NEGATIVE)
    backend = _choose_backend(str(args.get("backend") or _settings(ctx.config).get("backend", "auto")))
    note = ""
    if backend == "diffusers":
        path = _save_diffusers(
            ctx.config, prompt, negative, width, height, steps, seed, str(args.get("image") or "") or None
        )
    else:
        path = _save_procedural(prompt, width, height, seed, ctx.config, animated=False)
        note = (
            "\nNenhum modelo de IA estava disponível; gerei arte vetorial procedural. "
            "Ela não é uma imagem fotorrealista. Rode generation_status para habilitar o diffusers."
        )
    refs = _visual_search_context(args, prompt, ctx)
    bound_note = ""
    if bound:
        bound_note = "\nElementos (@): " + ", ".join(bound)
    if at_notes:
        bound_note += "\n" + " ".join(at_notes)
    return _truncate(
        f"imagem gerada com {backend}: {path}\n"
        f"prompt: {prompt}\nseed: {seed} · {width}×{height} · {steps} passos\n"
        f"Use open_file com path='{path}' para abrir.{note}{bound_note}{refs}"
    )


def _visual_search_context(args: dict[str, Any], prompt: str, ctx: ToolContext) -> str:
    """Nano Banana 2.1 usa image_search como contexto visual na geração; aqui cito as URLs, sem baixar."""
    from .search import PEOPLE_IMAGE_REFUSAL, blocks_people_image_search, parse_search_types

    types = parse_search_types(args.get("search_types") or args.get("search_type"), query="")
    ground = _flag(args.get("ground")) or "image_search" in types
    if not ground:
        return ""
    if blocks_people_image_search(prompt):
        return "\n\n" + PEOPLE_IMAGE_REFUSAL
    try:
        from .tools import image_search

        cited = image_search({"query": prompt, "max_results": int(args.get("max_results") or 4)}, ctx)
    except ToolError as exc:
        return f"\n\nContexto visual indisponível ({exc}). Gerei sem referências da web."
    return "\n\nContexto visual (image_search, Nano Banana 2.1 — citei, não baixei):\n" + cited


def generate_video(args: dict[str, Any], ctx: ToolContext) -> str:
    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        raise ToolError("prompt vazio")
    from .elements import expand_at_mentions

    prompt, bound, at_notes = expand_at_mentions(prompt, ctx.config)
    settings = _settings(ctx.config)
    width = max(256, min(int(args.get("width") or settings.get("video_width", 832)), 1920))
    height = max(256, min(int(args.get("height") or settings.get("video_height", 480)), 1080))
    steps = max(1, min(int(args.get("steps") or settings.get("steps", 24)), 80))
    frames = max(9, min(int(args.get("frames") or settings.get("frames", 33)), 300))
    fps = max(4, min(int(args.get("fps") or settings.get("fps", 16)), 60))
    seed = int(args.get("seed") if args.get("seed") is not None else random.randint(0, 2**32 - 1))
    negative = str(args.get("negative_prompt") or DEFAULT_NEGATIVE)
    person = str(args.get("person_generation") or "allow_all").strip().lower()
    if person in {"dont_allow", "dontallow", "block", "deny"}:
        negative = f"{negative}, pessoa famosa, celebridade, rosto reconhecível"
    backend = _choose_backend(str(args.get("backend") or settings.get("backend", "auto")))
    if backend == "diffusers":
        # Wan exige 4k+1 quadros e LTX 8k+1; lados múltiplos de 32 servem aos dois.
        width, height = width // 32 * 32, height // 32 * 32
        frames = (frames - 1) // 8 * 8 + 1
        path = _save_diffusers_video(ctx.config, prompt, negative, width, height, steps, seed, frames, fps)
        note = "" if path.suffix == ".mp4" else "\nPyAV ausente: salvei como GIF animado (pip install av para MP4)."
    else:
        path = _save_procedural(prompt, width, height, seed, ctx.config, animated=True)
        note = (
            "\nNenhum modelo de vídeo por IA estava disponível; gerei uma animação vetorial "
            "SVG (abre no navegador), não um MP4 fotorrealista. Rode generation_status "
            "para habilitar o diffusers."
        )
    refs = _video_search_context(args, prompt, ctx)
    bound_note = ""
    if bound:
        bound_note = "\nElementos (@): " + ", ".join(bound)
    if at_notes:
        bound_note += "\n" + " ".join(at_notes)
    return _truncate(
        f"vídeo/animação gerado com {backend}: {path}\n"
        f"prompt: {prompt}\nseed: {seed} · {width}×{height} · {frames} quadros · {fps} fps\n"
        f"Use open_file com path='{path}' para abrir.{note}{bound_note}{refs}"
    )


def _video_search_context(args: dict[str, Any], prompt: str, ctx: ToolContext) -> str:
    """Gemini/Veo no app: achar vídeos públicos + fatos da web. Veo API não tem google_search; aqui cito, não baixo."""
    from .search import parse_search_types

    types = parse_search_types(args.get("search_types") or args.get("search_type"), query="")
    ground = _flag(args.get("ground")) or "video_search" in types
    if not ground:
        return ""
    parts: list[str] = []
    try:
        from .tools import video_search, web_search

        parts.append(video_search({"query": prompt, "max_results": int(args.get("max_results") or 4)}, ctx))
        if _flag(args.get("ground")):
            parts.append(
                web_search(
                    {"query": prompt, "max_results": 3, "search_types": "web_search"},
                    ctx,
                )
            )
    except ToolError as exc:
        return f"\n\nContexto de vídeo indisponível ({exc}). Gerei sem referências da web."
    if not parts:
        return ""
    return (
        "\n\nContexto (achar vídeos + web, analogia Gemini/Veo — citei, não baixei):\n"
        + "\n\n".join(parts)
    )


def build_generation_tools() -> list[Tool]:
    return [
        Tool(
            "generation_status",
            "Verifica a geração local de imagens/vídeo (diffusers, GPU, modelos) e como habilitar.",
            _schema({}, []),
            generation_status,
            group="media",
        ),
        Tool(
            "generate_image",
            "Gera uma imagem localmente com diffusers, dentro do Infinite; fallback de arte vetorial procedural. Sem chave de API. @Nome liga um elemento da biblioteca local (Kling). Com ground=true, busca imagens na web.",
            _schema(
                {
                    "prompt": _str("descrição da imagem"),
                    "negative_prompt": _str("o que evitar"),
                    "width": _int("largura", 1024),
                    "height": _int("altura", 1024),
                    "steps": _int("passos de difusão", 24),
                    "seed": _int("semente; omita para aleatória"),
                    "image": _str("imagem de partida (opcional, img2img)"),
                    "ground": _bool("buscar imagens na web como contexto visual (Nano Banana 2.1)"),
                    "search_types": _str("web_search e/ou image_search"),
                    "backend": {
                        "type": "string",
                        "enum": ["auto", "diffusers", "procedural"],
                        "default": "auto",
                    },
                },
                ["prompt"],
            ),
            generate_image,
            group="media",
        ),
        Tool(
            "generate_video",
            "Gera vídeo local com um modelo de texto para vídeo do diffusers (MP4); sem modelo, cria animação SVG. @Nome liga elementos locais (Kling). Com ground=true, acha vídeos públicos.",
            _schema(
                {
                    "prompt": _str("descrição do vídeo"),
                    "negative_prompt": _str("o que evitar"),
                    "width": _int("largura", 832),
                    "height": _int("altura", 480),
                    "steps": _int("passos", 24),
                    "frames": _int("quadros", 33),
                    "fps": _int("quadros por segundo", 16),
                    "seed": _int("semente; omita para aleatória"),
                    "ground": _bool("achar vídeos públicos e fatos da web como contexto (Gemini/Veo)"),
                    "search_types": _str("video_search e/ou web_search"),
                    "person_generation": {
                        "type": "string",
                        "enum": ["allow_all", "dont_allow"],
                        "default": "allow_all",
                    },
                    "backend": {
                        "type": "string",
                        "enum": ["auto", "diffusers", "procedural"],
                        "default": "auto",
                    },
                },
                ["prompt"],
            ),
            generate_video,
            group="media",
        ),
    ]
