from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__
from .agent import Agent
from .audit import AuditLog
from .config import Config, load
from .journal import DailyJournal, NullJournal
from .llm import Brain
from .memory import Memory
from .permissions import Broker, ConsoleApprover, Policy, TelegramApprover
from .tools import build_registry

if TYPE_CHECKING:
    from .scheduler import Scheduler

COMMANDS = """
Comandos:
  /ajuda      mostra esta ajuda
  /memoria    últimos fatos salvos
  /diario     resumo do diário de hoje
  /auditoria  verifica a integridade do log
  /limpar     limpa o histórico da sessão
  /sair       encerra
"""


def _build_approver(cfg: Config):
    provider = str(cfg.approvals.get("provider", "console")).lower()
    if provider == "telegram":
        telegram = cfg.integrations.get("telegram", {})
        token = os.environ.get(telegram.get("token_env", ""), "")
        chat = os.environ.get(telegram.get("chat_id_env", ""), "")
        if token and chat:
            return TelegramApprover(token, chat, float(cfg.approvals.get("timeout_seconds", 180)))
        print("⚠️  Telegram configurado mas sem token/chat; usando o terminal.")
    return ConsoleApprover()


def build_agent(
    cfg: Config,
    verbose: bool = True,
    approver=None,
    extra_hook=None,
    remote=None,
) -> Agent:
    audit = AuditLog(cfg.audit_path)
    memory = Memory(cfg.memory_path)
    broker = Broker(Policy(cfg.policy), audit, approver or _build_approver(cfg))
    registry = build_registry(cfg)
    brain = Brain(cfg, tools=registry.names())
    if bool(cfg.journal.get("enabled", True)):
        journal = DailyJournal(cfg.journal_dir)
    else:
        journal = NullJournal()

    def on_event(kind: str, data) -> None:
        if extra_hook is not None:
            try:
                extra_hook(kind, data)
            except Exception:  # noqa: BLE001 — telemetria nunca derruba o agente
                pass
        if not verbose:
            return
        if kind == "model" and isinstance(data, str):
            print(f"  · entendimento: {data}")
        elif kind == "tool":
            name, args = data
            preview = ", ".join(f"{key}={str(value)[:60]!r}" for key, value in args.items())
            print(f"  → {name}({preview})")
        elif kind == "denied":
            name, reason = data
            print(f"  ⛔ {name}: {reason}")
        elif kind == "final":
            pass

    agent = Agent(
        cfg, brain, registry, broker, memory, audit, on_event=on_event, remote=remote, journal=journal
    )
    agent.registry_names = registry.names()  # type: ignore[attr-defined]
    return agent


def start_reminders(cfg: Config, agent: Agent, notify) -> Scheduler:
    """Thread que dispara os lembretes vencidos enquanto o Infinite estiver aberto."""
    from .scheduler import ReminderStore, Scheduler

    def on_due(item: dict) -> None:
        agent.audit.append({"event": "reminder", "id": item.get("id"), "text": item.get("text")})
        agent.journal.note(f"lembrete disparado: {item.get('text')}")
        notify(item)

    scheduler = Scheduler(ReminderStore(cfg.data_dir / "scheduler.db"), on_due=on_due)
    agent.ctx.scheduler = scheduler
    scheduler.start()
    start_home(cfg, agent, notify)
    return scheduler


def start_home(cfg: Config, agent: Agent, notify):
    """Núcleo da casa (homecore.py): sensores do PC e automações enquanto o Infinite estiver aberto."""
    from .homecore import HomeCore, HomeEngine

    settings = cfg.raw.get("home", {}) if isinstance(cfg.raw, dict) else {}
    if settings.get("enabled", True) is False:
        return None
    core = HomeCore.for_dir(agent.offline_dir or cfg.data_dir)
    agent.ctx.home = core

    def on_notify(message: str) -> None:
        agent.audit.append({"event": "home_notify", "chars": len(message)})
        agent.journal.note(f"aviso da casa: {message}")
        notify({"id": None, "text": f"Casa: {message}", "due": None})

    core.on_notify = on_notify
    _attach_links(core, settings)
    engine = HomeEngine(core, float(settings.get("interval_seconds", 20)))
    engine.start()
    agent.home_engine = engine  # type: ignore[attr-defined]
    return engine


def _start_hub(cfg: Config):
    """Um cérebro neste PC + hub para PC, celular e relógio."""
    from . import push
    from .server import Hub, MapiServer, RemoteApprover

    hub = Hub()
    hub.on_notify = lambda title, body, extra=None: push.notify(cfg.data_dir, title, body, extra)
    approver = RemoteApprover(hub, float(cfg.approvals.get("timeout_seconds", 180)))
    server = MapiServer(cfg, hub)
    server.agent = build_agent(
        cfg, approver=approver, extra_hook=server.on_event, remote=hub
    )

    def remind(item: dict) -> None:
        print(f"⏰ Lembrete: {item['text']}")
        hub.publish({"type": "reminder", "id": item.get("id"), "text": item["text"], "due": item.get("due")})

    start_reminders(cfg, server.agent, remind)
    return server, hub


def _run_desktop(cfg: Config, server, hub, host: str, port: int, use_tls: bool) -> int:
    try:
        from .desktop_app.main import run_panel
    except ImportError:
        print('painel desktop requer PySide6: pip install -e ".[desktop]"')
        return 1
    import threading

    from .server import run_server

    thread = threading.Thread(
        target=run_server, args=(server, host, port, use_tls), daemon=True, name="infinite-hub"
    )
    thread.start()
    return run_panel(server, hub)


def _attach_links(core, settings: dict) -> None:
    """Liga o broker MQTT de [home.mqtt] e a ponte Hue já pareada (data/hue.json)."""
    import os

    from .homelink import HueBridge, MqttLink, load_hue_account
    from .hometools import HUE_ACCOUNT

    mqtt = settings.get("mqtt") or {}
    host = str(mqtt.get("host") or "").strip()
    if host and core.mqtt is None:
        link = MqttLink(
            host, int(mqtt.get("port", 1883)), str(mqtt.get("username") or ""),
            os.environ.get(str(mqtt.get("password_env") or "MAPI_MQTT_PASSWORD"), ""),
        )
        core.attach_mqtt(link)
        link.start()
    account = load_hue_account(core.path.parent / HUE_ACCOUNT)
    if account["host"] and account["username"] and core.hue is None:
        core.attach_hue(HueBridge(account["host"], account["username"]))


def _run_hud(cfg: Config) -> int:
    try:
        from .desktop_app.hud import run_hud
    except ImportError:
        print('o HUD requer PySide6: pip install -e ".[desktop]"')
        return 1
    agent = build_agent(cfg, verbose=False)
    return run_hud(cfg, agent, on_ready=lambda notify: start_reminders(cfg, agent, notify))


def doctor(cfg: Config) -> int:
    from .voice import voice_status

    ok = True
    print(f"Infinite {__version__}")
    owner = cfg.identity.get("user", "Rodrigo")
    print(f"  raiz:    {cfg.root}")
    print(f"  dados:   {cfg.data_dir}")
    print(f"  política:{cfg.root / 'config' / 'policy.toml'}")
    print(f"  uso:     pessoal exclusivo ({owner}) — nada além disso")

    try:
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        probe = cfg.data_dir / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print("  dados graváveis: sim")
    except OSError as exc:
        ok = False
        print(f"  dados graváveis: NÃO ({exc})")

    brain = Brain(cfg, tools=build_registry(cfg).names())
    print(f"  entendimento próprio: {len(brain.nlu.intents)} intenções (padrões + classificador)")
    engine = brain.engine.status()
    if "torch" in engine:
        gpu = engine["gpu"] or "sem GPU CUDA (usa a CPU)"
        print(f"  PyTorch {engine['torch']}: {gpu}")
    else:
        print(f"  PyTorch: {engine.get('error')}")
    if engine.get("ready"):
        accuracy = engine.get("accuracy")
        hit = f", acerto {accuracy:.0%}" if isinstance(accuracy, (int, float)) else ""
        print(
            f"  LLM própria: {engine.get('size')} com {engine.get('parameters', 0):,} parâmetros, "
            f"passo {engine.get('step')}, perda {engine.get('val_loss')}{hit} ({engine.get('trained_at')})"
        )
    else:
        print("  LLM própria: ainda não treinada (rode: infinite --train); o NLU responde sozinho")
    print(f"    checkpoint: {engine['directory']}")

    audit_ok, total, message = AuditLog.verify(cfg.audit_path)
    print(f"  auditoria: {message} ({total} eventos)")
    ok = ok and audit_ok

    if bool(cfg.journal.get("enabled", True)):
        print(f"  diário: {cfg.journal_dir} (um arquivo por dia)")
    else:
        print("  diário: desligado")

    from . import offline

    chosen = offline.mode(cfg)
    state = "online" if offline.is_online(cfg, force=True) else "offline"
    print(f"  internet: {state}" + ("" if chosen == "auto" else f" (forçado: {chosen})"))
    print("  sem internet, o Infinite usa:")
    for item, ready, detail in offline.readiness(cfg):
        print(f"    {'ok ' if ready else '—  '} {item}: {detail}")

    from .homecore import HomeCore

    home = HomeCore.for_dir(cfg.data_dir)
    from .homecore import DEVICE_KINDS
    from .homelink import load_hue_account
    from .hometools import HUE_ACCOUNT

    devices = sum(1 for kind in home.kinds.values() if kind in DEVICE_KINDS)
    print(
        f"  casa deste PC: {devices} aparelho(s), {len(home.automations)} automação(ões), "
        f"{len(home.scenes())} cena(s), 3 sensores do PC"
    )
    mqtt = (cfg.raw.get("home", {}) if isinstance(cfg.raw, dict) else {}).get("mqtt") or {}
    hue = load_hue_account(cfg.data_dir / HUE_ACCOUNT)
    print(
        "    MQTT: " + (f"broker {mqtt['host']}:{mqtt.get('port', 1883)}" if mqtt.get("host") else "não configurado")
        + " · Hue: " + (f"ponte {hue['host']} pareada" if hue["username"] else "não pareada")
    )

    from . import learning

    learn = learning.settings(cfg)
    learner = learning.Learner.for_dir(cfg.data_dir, learn["confirmations"]) if learn["enabled"] else None
    if learner is None:
        print("  aprendizado no uso: desligado em [learning]")
    else:
        counts = learner.counts()
        print(
            f"  aprendizado no uso: {counts['frases']} frase(s) aprendida(s), {counts['em_observacao']} em observação, "
            f"{counts['atalhos']} atalho(s), {counts['corrigidas']} correção(ões)"
        )

    status = voice_status()
    for name, present in status.items():
        print(f"  {name}: {'ok' if present else 'ausente'}")
    print("  voz falada: grave/suave (MMS local ou SAPI + tom mais baixo)")
    return 0 if ok else 1


def _print_progress(event: dict) -> None:
    stage = event.get("stage")
    if stage == "corpus":
        print(f"  · montando o corpus a partir de {event['intents']} intenções e dos textos do projeto…")
    elif stage == "tokenizer":
        print(
            f"  · {event['docs']} documentos ({event['dialogues']} diálogos, {event['knowledge_docs']} trechos de "
            f"conhecimento, {event['custom_dialogues']} diálogos seus); treinando o tokenizer…"
        )
    elif stage == "model":
        print(
            f"  · modelo {event['size']}: {event['parameters']:,} parâmetros, vocabulário {event['vocab_size']}, "
            f"{event['train_tokens']:,} tokens de treino, {event['steps']} passos em {event['device']}"
        )
    elif stage == "train":
        mark = " ★" if event.get("best") else ""
        print(
            f"  passo {event['step']:>6}/{event['steps']}  perda {event['train_loss']:.3f}  "
            f"validação {event['val_loss']:.3f}{mark}  ({event['seconds']:.0f}s)"
        )
    elif stage == "interrupted":
        print("  · interrompido; guardando o melhor checkpoint…")
    elif stage == "eval":
        print("  · medindo o acerto em frases fora do treino…")


def train_command(cfg: Config, steps: int | None, size: str | None) -> int:
    from .lm.train import train

    print("Treinando a LLM própria do Infinite (do zero, neste PC). Ctrl+C para parar com segurança.")
    try:
        meta = train(cfg, steps=steps, size=size, on_progress=_print_progress)
    except (RuntimeError, ValueError) as exc:
        print(f"erro: {exc}")
        return 1
    accuracy = meta.get("accuracy", {})
    print(
        f"\nPronto: {meta['parameters']:,} parâmetros, passo {meta.get('step')}, perda de validação "
        f"{meta.get('val_loss')}, {meta['seconds']:.0f}s."
    )
    print(
        f"Acerto em {accuracy.get('frases', 0)} frases novas: intenção {accuracy.get('intencao', 0):.0%}, "
        f"chamada exata {accuracy.get('exata', 0):.0%}."
    )
    for miss in accuracy.get("erros", [])[:5]:
        print(f"  ✗ {miss['frase']!r}: esperado {miss['esperado']}, obtido {miss['obtido']}")
    print(f"Checkpoint: {cfg.brain.checkpoint_dir}")
    vectors_command(cfg)
    return 0


def vectors_command(cfg: Config) -> int:
    """Vetores de palavras da busca vetorial (segundos; mesmos textos do corpus)."""
    from .vectors import train_word_vectors, vectors_dir

    try:
        meta = train_word_vectors(cfg)
    except Exception as exc:  # noqa: BLE001 — sem vetores a busca segue só lexical
        print(f"vetores de palavras: não treinei ({type(exc).__name__}: {exc})")
        return 1
    print(
        f"Vetores de palavras: {meta['words']} palavras × {meta['dim']} dimensões de {meta['texts']} textos, "
        f"{meta['seconds']:.0f}s → {vectors_dir(cfg.data_dir)}"
    )
    return 0


def repl(cfg: Config) -> int:
    agent = build_agent(cfg)
    name = cfg.identity.get("name", "Infinite")
    start_reminders(cfg, agent, lambda item: print(f"\n⏰ Lembrete: {item['text']}\n\nvocê: ", end="", flush=True))
    print(f"{name} {__version__} — digite /ajuda para comandos.")
    while True:
        try:
            line = input("\nvocê: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.startswith("/"):
            command = line.lower()
            if command in {"/sair", "/exit", "/quit"}:
                return 0
            if command == "/ajuda":
                print(COMMANDS)
                continue
            if command == "/memoria":
                facts = agent.memory.recent_facts(15)
                print("\n".join(f"- {fact}" for fact in facts) or "(vazio)")
                continue
            if command == "/diario":
                print(agent.journal.today_summary())
                continue
            if command == "/auditoria":
                ok, total, message = AuditLog.verify(cfg.audit_path)
                print(f"{'ok' if ok else 'FALHA'}: {message} ({total} eventos)")
                continue
            if command == "/limpar":
                agent.history.clear()
                print("histórico limpo")
                continue
            print("comando desconhecido; use /ajuda")
            continue

        try:
            answer = agent.run(line)
        except Exception as exc:  # noqa: BLE001
            print(f"erro: {type(exc).__name__}: {exc}")
            continue
        print(f"\n{name}: {answer}")


def _force_utf8() -> None:
    """O console do Windows abre em cp1252 e quebra com acentos/setas."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    if argv is None:
        argv = sys.argv[1:]
    if getattr(sys, "frozen", False) and not argv:
        stem = Path(sys.executable).stem.lower()
        if stem in {"infinite", "infinitecontrolpanel"}:
            argv = ["--desktop"]
    parser = argparse.ArgumentParser(
        prog="infinite", description="Assistente pessoal local com autorização explícita."
    )
    parser.add_argument("prompt", nargs="*", help="pergunta única; sem isso abre o modo interativo")
    parser.add_argument("--voice", action="store_true", help="modo voz contínuo")
    parser.add_argument("--speak", nargs="*", metavar="TEXTO", help="fala um texto com a voz do Infinite e sai")
    parser.add_argument("--serve", action="store_true", help="sobe o hub local (PC, celular e relógio)")
    parser.add_argument("--desktop", action="store_true", help="painel do computador + hub para celular e relógio")
    parser.add_argument("--host", default=None, help="endereço do servidor (padrão: config)")
    parser.add_argument("--port", type=int, default=None, help="porta do servidor (padrão: config)")
    parser.add_argument("--no-tls", action="store_true", help="HTTP simples (celular bloqueará câmera/mic)")
    parser.add_argument("--doctor", action="store_true", help="diagnóstico de ambiente")
    parser.add_argument("--train", action="store_true", help="treina a LLM própria do Infinite neste PC")
    parser.add_argument("--prepare-offline", action="store_true",
                        help="baixa agora os modelos de voz para funcionar sem internet depois")
    parser.add_argument("--train-vectors", action="store_true", help="treina só os vetores da busca vetorial")
    parser.add_argument("--hud", action="store_true", help="HUD: faixa sempre visível com estado e campo de comando")
    parser.add_argument("--train-web", action="store_true", help="estuda na internet (sem Wikipedia) e grava no corpus")
    parser.add_argument("--cycles", type=int, default=None, help="ciclos do --train-web (padrão: 1000, máx: 100000)")
    parser.add_argument("--steps", type=int, default=None, help="passos de treino (padrão: config)")
    parser.add_argument("--size", default=None, help="mini | pequeno | medio | grande (padrão: config)")
    parser.add_argument("--root", type=Path, default=None, help="diretório do projeto")
    args = parser.parse_args(argv)

    try:
        cfg = load(args.root)
    except (FileNotFoundError, ValueError) as exc:
        print(f"erro: {exc}")
        return 2

    from . import offline

    # Antes de qualquer biblioteca de modelo ser importada: sem rede, elas usam só o que está no PC.
    online = offline.apply_environment(cfg)

    if args.doctor:
        return doctor(cfg)

    if args.prepare_offline:
        print("Baixando os modelos de voz para o Infinite funcionar sem internet…")
        for line in offline.prepare(cfg):
            print(f"  {line}")
        return 0

    if not online and not (args.train or args.train_vectors or args.speak is not None):
        print("Sem internet: sigo com o que está neste PC (as buscas na web respondem com o que foi guardado).")

    if args.speak is not None:
        from .tts import speak

        text = " ".join(args.speak).strip() or "Olá Rodrigo. Eu sou o Infinite."
        if not speak(text, dict(cfg.voice)):
            print("não consegui falar (instale numpy e pyttsx3, ou transformers para o MMS).")
            return 1
        return 0

    if args.train_web:
        from .selftrain import SelfTrainer

        if not online:
            print("Sem internet: o --train-web precisa de rede. Para treinar com o que já está aqui: infinite --train")
            return 1
        cycles = int(args.cycles or 1000)
        print(f"Treino intensivo na internet: {cycles} ciclos. Sem Wikipedia. Ctrl+C guarda o que já leu.")
        trainer = SelfTrainer(cfg.root)

        def _web_progress(event: dict) -> None:
            print(
                f"  ciclo {event['cycle']:>6}/{event['total']}  "
                f"+{event['trained']} novos  total {event['knowledge']}  "
                f"{event.get('query', '')[:70]}"
            )

        try:
            result = trainer.train_cycle(None, cycles, on_progress=_web_progress)
        except KeyboardInterrupt:
            trainer.save()
            print("interrompido; conhecimento parcial gravado em data/treinamento")
            return 130
        print(
            f"Ciclos {result['cycles']}: +{result['trained']} itens "
            f"(total {result['total']}; wiki ignorada {result['skipped_wiki']})"
        )
        print("Agora treino a LLM própria com esse corpus.")
        return train_command(cfg, args.steps, args.size)

    if args.train:
        return train_command(cfg, args.steps, args.size)

    if args.train_vectors:
        return vectors_command(cfg)

    if args.hud:
        return _run_hud(cfg)

    if args.serve or args.desktop:
        server, hub = _start_hub(cfg)
        host = args.host or str(cfg.server.get("host", "0.0.0.0"))
        port = args.port or int(cfg.server.get("port", 8765))
        use_tls = (not args.no_tls) and bool(cfg.server.get("tls", True))
        if args.desktop:
            return _run_desktop(cfg, server, hub, host, port, use_tls)
        from .server import run_server

        try:
            run_server(server, host, port, use_tls)
        except KeyboardInterrupt:
            pass
        return 0

    if args.voice:
        from .voice import run_voice

        agent = build_agent(cfg)
        start_reminders(cfg, agent, lambda item: print(f"⏰ Lembrete: {item['text']}"))
        try:
            run_voice(agent, cfg)
        except KeyboardInterrupt:
            pass
        return 0

    if args.prompt:
        agent = build_agent(cfg)
        question = " ".join(args.prompt)
        try:
            print(agent.run(question))
        except Exception as exc:  # noqa: BLE001
            print(f"erro: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        return 0

    try:
        return repl(cfg)
    except KeyboardInterrupt:
        return 0
