"""Casa deste PC no painel: aparelhos, cenas e automações do núcleo (homecore.py).

Cada botão chama a mesma ferramenta que a conversa usaria, pelo mesmo freio do
agente (`Agent._execute`): ativar cena, mexer em aparelho e criar automação
pedem autorização no nível da política, igual a um pedido escrito.
"""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader

_SWITCHABLE = {"light", "switch", "fan", "input_boolean", "media_player", "cover"}


class _Bridge(QObject):
    done = Signal(str)


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.Stretch)
    return table


def _buttons(*pairs: tuple[str, Any]) -> QWidget:
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(2, 0, 2, 0)
    row.setSpacing(4)
    for label, action in pairs:
        btn = QPushButton(label)
        btn.clicked.connect(action)
        row.addWidget(btn)
    return box


class HouseView(QWidget):
    def __init__(self):
        super().__init__()
        self.bridge = _Bridge()
        self.bridge.done.connect(self._finished)
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        layout.addWidget(PageHeader("Casa", "Aparelhos, cenas e automações deste PC, sem servidor."))

        self.summary = QLabel("")
        self.summary.setObjectName("cardSub")
        layout.addWidget(self.summary)

        layout.addWidget(QLabel("Aparelhos e sensores"))
        self.devices = _table(["Entidade", "Nome", "Estado", "Mudou em", ""])
        layout.addWidget(self.devices, 3)

        layout.addWidget(QLabel("Cenas"))
        self.scenes = _table(["Cena", "Aparelhos", ""])
        layout.addWidget(self.scenes, 1)

        layout.addWidget(QLabel("Automações"))
        self.automations = _table(["Estado", "Regra", "Último disparo", ""])
        layout.addWidget(self.automations, 2)

        new_row = QHBoxLayout()
        self.rule = QLineEdit()
        self.rule.setPlaceholderText("Nova automação: quando a ram passar de 90, me avise memória alta")
        self.rule.returnPressed.connect(self.create_automation)
        create = QPushButton("Criar")
        create.clicked.connect(self.create_automation)
        new_row.addWidget(self.rule, 1)
        new_row.addWidget(create)
        layout.addLayout(new_row)

        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.PlainText)
        layout.addWidget(self.result)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reload)
        self.timer.start(5000)
        self.reload()

    # ------------------------------------------------------------- dados
    def _core(self):
        agent = runtime.agent
        ctx = getattr(agent, "ctx", None)
        return getattr(ctx, "home", None)

    def reload(self) -> None:
        core = self._core()
        if core is None:
            self.summary.setText("O núcleo da casa ainda não ligou neste processo ([home] enabled = false?).")
            for table in (self.devices, self.scenes, self.automations):
                table.setRowCount(0)
            return
        states = [s for s in core.listing() if s.domain not in {"automation", "scene"}]
        scenes = core.scenes()
        self.summary.setText(
            f"{len(states)} aparelho(s)/sensor(es) · {len(scenes)} cena(s) · {len(core.automations)} automação(ões)"
        )
        self._fill_devices(states)
        self._fill_scenes(scenes)
        self._fill_automations(core)

    def _fill_devices(self, states) -> None:
        self.devices.setRowCount(len(states))
        for row, state in enumerate(states):
            unit = state.attributes.get("unit_of_measurement") or ""
            shown = {"unknown": "sem leitura", "unavailable": "fora do ar"}.get(state.state)
            value = shown or f"{state.state} {unit}".strip()
            values = [state.entity_id, state.name, value, _short(state.last_changed)]
            for col, value in enumerate(values):
                self.devices.setItem(row, col, QTableWidgetItem(value))
            if state.domain in _SWITCHABLE:
                eid = state.entity_id
                self.devices.setCellWidget(row, 4, _buttons(
                    ("Ligar", lambda _=False, e=eid: self._run("home_set", {"entity_id": e, "action": "on"})),
                    ("Desligar", lambda _=False, e=eid: self._run("home_set", {"entity_id": e, "action": "off"})),
                ))
            else:
                self.devices.removeCellWidget(row, 4)

    def _fill_scenes(self, scenes) -> None:
        self.scenes.setRowCount(len(scenes))
        for row, (_slug, name, states) in enumerate(scenes):
            self.scenes.setItem(row, 0, QTableWidgetItem(name))
            self.scenes.setItem(row, 1, QTableWidgetItem(", ".join(f"{e}={v['state']}" for e, v in states.items())))
            self.scenes.setCellWidget(row, 2, _buttons(
                ("Ativar", lambda _=False, n=name: self._run("scene_activate", {"name": n})),
            ))

    def _fill_automations(self, core) -> None:
        from mapi.homecore import describe

        items = list(core.automations.items())
        self.automations.setRowCount(len(items))
        for row, (slug, item) in enumerate(items):
            state = core.states.get(f"automation.{slug}")
            on = state is not None and state.state == "on"
            last = state.attributes.get("last_triggered") if state else None
            self.automations.setItem(row, 0, QTableWidgetItem("ligada" if on else "desligada"))
            self.automations.setItem(row, 1, QTableWidgetItem(f"{item['name']}: {describe(item['spec'], core)}"))
            self.automations.setItem(row, 2, QTableWidgetItem(_short(last) if last else "nunca"))
            name = item["name"]
            self.automations.setCellWidget(row, 3, _buttons(
                ("Desligar" if on else "Ligar",
                 lambda _=False, n=name, flag=not on: self._run("automation_set", {"name": n, "enabled": flag})),
                ("Apagar", lambda _=False, n=name: self._run("automation_remove", {"name": n})),
            ))

    # ----------------------------------------------------------- ações
    def create_automation(self) -> None:
        rule = self.rule.text().strip()
        if rule:
            self.rule.clear()
            self._run("automation_create", {"rule": rule})

    def _run(self, tool: str, args: dict[str, Any]) -> None:
        agent = runtime.agent
        if agent is None or self._busy:
            return
        self._busy = True
        self.result.setText("…")

        def work() -> None:
            try:
                _status, message = agent._execute(tool, args)  # noqa: SLF001 — mesmo freio da conversa
            except Exception as exc:  # noqa: BLE001 — erro aparece na tela, não derruba o painel
                message = f"Erro: {type(exc).__name__}: {exc}"
            self.bridge.done.emit(str(message))

        threading.Thread(target=work, daemon=True, name="infinite-casa").start()

    def _finished(self, message: str) -> None:
        self._busy = False
        self.result.setText(message)
        self.reload()


def _short(stamp: str | None) -> str:
    if not stamp:
        return ""
    try:
        from mapi.hometools import _local  # noqa: PLC2701 — mesmo formato da conversa

        return _local(stamp)
    except Exception:  # noqa: BLE001
        return str(stamp)[:16].replace("T", " ")
