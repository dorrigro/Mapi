"""Ferramentas de segurança, privacidade e hardening."""

from __future__ import annotations

from typing import Any

from .hardening import get_privacy_policy, get_security
from .tools import Tool, ToolContext, ToolError, _schema, _str, _truncate


def privacy_policy(args: dict[str, Any], ctx: ToolContext) -> str:
    policy = get_privacy_policy()
    if args.get("format") == "json":
        import json
        return json.dumps(policy.to_dict(), ensure_ascii=False, indent=2)
    return policy.summary()


def security_status(args: dict[str, Any], ctx: ToolContext) -> str:
    security = get_security()
    status = security.get_security_status()
    lines = [
        "SEGURANÇA EM MÚLTIPLAS CAMADAS",
        "=" * 40,
        f"Versão: {status['versao']}",
        f"LGPD Conforme: {'Sim' if status['lgpd_conforme'] else 'Não'}",
        f"Modo: {status['modo']}",
        f"Eventos totais: {status['eventos_totais']}",
        f"IPs bloqueados: {status['ips_bloqueados']}",
        f"Ameaças conhecidas: {status['ameacas_conhecidas']}",
        "",
        "Camadas ativas:",
    ]
    for layer in status['camadas_ativas']:
        lines.append(f"  ✓ {layer}")
    if status['eventos_recentes']:
        lines.append("")
        lines.append("Eventos recentes:")
        for ev in status['eventos_recentes'][-5:]:
            sev = ev.get('severity', '?').upper()
            lines.append(f"  [{sev}] {ev.get('kind')}: {ev.get('message')[:60]}")
    return "\n".join(lines)


def security_events(args: dict[str, Any], ctx: ToolContext) -> str:
    security = get_security()
    try:
        import json
        with security.events_log.open("r", encoding="utf-8") as f:
            events = [json.loads(line) for line in f if line.strip()]
        limit = int(args.get("limit", 20))
        events = events[-limit:]
        if not events:
            return "Nenhum evento de segurança registrado."
        lines = ["EVENTOS DE SEGURANÇA (mais recentes):", ""]
        for ev in events:
            lines.append(f"[{ev.get('timestamp','')[:19]}] [{ev.get('severity','').upper()}] {ev.get('kind')}")
            lines.append(f"  {ev.get('message')}")
            if ev.get('blocked'):
                lines.append("  → BLOQUEADO")
            lines.append("")
        return "\n".join(lines)
    except Exception as exc:
        return f"Erro ao ler eventos: {exc}"


def block_ip(args: dict[str, Any], ctx: ToolContext) -> str:
    ip = str(args.get("ip", "")).strip()
    if not ip:
        raise ToolError("IP não informado")
    security = get_security()
    security.blocked_ips.add(ip)
    security.save_blocklist()
    from .hardening import SecurityEvent
    event = SecurityEvent("ip_bloqueado_manual", "high", f"IP bloqueado manualmente: {ip}", {"ip": ip}, blocked=True)
    security.log_event(event)
    return f"IP {ip} adicionado à lista de bloqueio. Acesso negado."


def report_threat(args: dict[str, Any], ctx: ToolContext) -> str:
    kind = str(args.get("kind", "desconhecido"))
    details = {"descricao": str(args.get("description", "")), "origem": str(args.get("source", ""))}
    security = get_security()
    event = security.report_threat(kind, details, severity="high")
    return (
        f"⚠️ AMEAÇA REPORTADA E AGUARDANDO DECISÃO\n\n"
        f"Tipo: {event.kind}\n"
        f"Severidade: {event.severity}\n"
        f"Mensagem: {event.message}\n\n"
        "Nenhuma ação automática foi tomada. Aguardando autorização do usuário."
    )


def build_hardening_tools() -> list[Tool]:
    return [
        Tool(
            "privacy_policy",
            "Exibe a política de privacidade conforme LGPD (100% local, sem compartilhamento).",
            _schema({"format": _str("json ou texto (padrão)")}, []),
            privacy_policy,
            group="security",
        ),
        Tool(
            "security_status",
            "Status das múltiplas camadas de segurança (firewall, rate-limit, detecção de ataques).",
            _schema({}, []),
            security_status,
            group="security",
        ),
        Tool(
            "security_events",
            "Histórico de eventos de segurança (tentativas de invasão, malware, injeção).",
            _schema({"limit": {"type": "integer", "default": 20}}, []),
            security_events,
            group="security",
        ),
        Tool(
            "block_ip",
            "Bloqueia um IP suspeito imediatamente (camada de firewall).",
            _schema({"ip": _str("endereço IP")}, ["ip"]),
            block_ip,
            group="security",
        ),
        Tool(
            "report_threat",
            "Reporta uma ameaça detectada e aguarda decisão do usuário (nunca age sozinho).",
            _schema({
                "kind": _str("tipo: malware|acesso_nao_autorizado|phishing|outro"),
                "description": _str("descrição da ameaça"),
                "source": _str("origem"),
            }, ["kind", "description"]),
            report_threat,
            group="security",
        ),
    ]
