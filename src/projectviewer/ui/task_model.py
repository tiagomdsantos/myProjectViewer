"""Modelo Qt (árvore) que expõe as tarefas do projeto para a QTreeView."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Callable, Optional

from PySide6.QtCore import QAbstractItemModel, QDate, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont

from .. import editing
from ..model import Project, Task

DATE_FMT = "%d/%m/%y"

COLUMNS = [
    ("id", "ID"),
    ("notes", "📝"),
    ("name", "Nome da tarefa"),
    ("duration", "Duração"),
    ("start", "Início"),
    ("finish", "Término"),
    ("pct", "% Concl."),
    ("preds", "Predecessoras"),
    ("resources", "Recursos"),
]
COL = {key: i for i, (key, _) in enumerate(COLUMNS)}

TaskRole = Qt.UserRole + 1

EDITABLE = {"name", "duration", "start", "finish", "pct", "preds", "resources"}
EDITABLE_SUMMARY = {"name", "preds"}  # datas/duração/% de resumos são calculados


def parse_resources(text: str) -> list[str]:
    """"Ana, Bruno; Carla" -> ["Ana", "Bruno", "Carla"] (sem repetições)."""
    out: list[str] = []
    for part in re.split(r"[;,]", text):
        name = " ".join(part.split())
        if name and name.lower() not in (n.lower() for n in out):
            out.append(name)
    return out


class TaskTreeModel(QAbstractItemModel):
    #: emitido quando o projeto passa a ter (ou deixa de ter) alterações não salvas
    modifiedChanged = Signal(bool)
    #: emitido após qualquer alteração (para o Gantt e a barra de status)
    projectEdited = Signal()
    #: mensagem para o usuário quando uma edição é recusada
    editError = Signal(str)

    def __init__(self, project: Optional[Project] = None, parent=None):
        super().__init__(parent)
        self._project = project or Project()
        self._uid_to_id: dict[int, Optional[int]] = {}
        self._modified = False
        self.history = editing.History()
        self._reindex()

    # -- dados -------------------------------------------------------------
    def set_project(self, project: Project) -> None:
        self.beginResetModel()
        self._project = project
        self._reindex()
        self.endResetModel()
        self.history.clear()
        self.set_modified(False)

    def is_modified(self) -> bool:
        return self._modified

    def set_modified(self, value: bool) -> None:
        if value != self._modified:
            self._modified = value
            self.modifiedChanged.emit(value)

    # -- edição --------------------------------------------------------------
    def run(self, label: str, fn: Callable[[Project], Any]) -> Any:
        """Executa uma alteração estrutural com suporte a desfazer."""
        self.history.record(label, self._project)
        self.beginResetModel()
        try:
            result = fn(self._project)
        finally:
            self._reindex()
            self.endResetModel()
        self.set_modified(True)
        self.projectEdited.emit()
        return result

    def undo(self) -> bool:
        return self._restore(self.history.undo(self._project))

    def redo(self) -> bool:
        return self._restore(self.history.redo(self._project))

    def _restore(self, snapshot: Optional[Project]) -> bool:
        if snapshot is None:
            return False
        self.beginResetModel()
        self._project = snapshot
        self._reindex()
        self.endResetModel()
        self.set_modified(True)
        self.projectEdited.emit()
        return True

    def project(self) -> Project:
        return self._project

    def _reindex(self) -> None:
        self._uid_to_id = {t.uid: t.id for t in self._project.walk()}

    def task(self, index: QModelIndex) -> Optional[Task]:
        return index.internalPointer() if index.isValid() else None

    def _siblings(self, task: Optional[Task]) -> list[Task]:
        if task is None:
            return self._project.tasks
        return task.children

    def index_for_task(self, task: Task, column: int = 0) -> QModelIndex:
        siblings = self._siblings(task.parent)
        return self.createIndex(siblings.index(task), column, task)

    # -- QAbstractItemModel ------------------------------------------------
    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        children = self._siblings(self.task(parent))
        return self.createIndex(row, column, children[row])

    def parent(self, index: QModelIndex) -> QModelIndex:  # type: ignore[override]
        task = self.task(index)
        if task is None or task.parent is None:
            return QModelIndex()
        return self.index_for_task(task.parent)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid() and parent.column() != 0:
            return 0
        return len(self._siblings(self.task(parent)))

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(COLUMNS)

    def headerData(self, section: int, orientation, role=Qt.DisplayRole) -> Any:
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section][1]
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole and section == COL["notes"]:
            return "Indicador de notas"
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        task = self.task(index)
        key = COLUMNS[index.column()][0]
        allowed = EDITABLE_SUMMARY if task.summary else EDITABLE
        if key in allowed and not (task.milestone and key in ("finish", "pct")):
            flags |= Qt.ItemIsEditable
        return flags

    def setData(self, index: QModelIndex, value: Any, role: int = Qt.EditRole) -> bool:
        task = self.task(index)
        if task is None or role != Qt.EditRole or not (self.flags(index) & Qt.ItemIsEditable):
            return False
        key = COLUMNS[index.column()][0]
        if key == "name":
            value = str(value).strip()
            if not value or value == task.name:
                return False
        elif key == "duration":
            days = editing.parse_days(str(value))
            if days is None or days == task.duration_days:
                return False
        elif key in ("start", "finish"):
            if isinstance(value, QDate):
                value = datetime(value.year(), value.month(), value.day(), 8)
            if not isinstance(value, datetime):
                return False
        elif key == "pct":
            value = min(max(float(value), 0.0), 100.0)
        elif key == "preds":
            try:
                value = editing.parse_predecessors(self._project, task, str(value))
            except ValueError as exc:
                self.editError.emit(str(exc))
                return False
            if value == task.predecessors:
                return False
        elif key == "resources":
            value = parse_resources(str(value))
            if value == task.resources:
                return False

        self.history.record(f"Editar {COLUMNS[index.column()][1].lower()}", self._project)
        if key == "name":
            task.name = value
        elif key == "duration":
            editing.set_duration(task, days)
        elif key == "start":
            editing.set_start(task, value)
        elif key == "finish":
            editing.set_finish(task, value)
        elif key == "pct":
            task.percent_complete = value
        elif key == "preds":
            task.predecessors = value
        elif key == "resources":
            task.resources = value
        if key in ("duration", "start", "finish", "preds"):
            editing.reschedule(self._project, [task])
        else:
            editing.refresh(self._project)
        self._changed()
        return True

    def set_notes(self, task: Task, text: str) -> bool:
        if text == task.notes:
            return False
        self.history.record("Editar notas", self._project)
        task.notes = text
        self._changed()
        return True

    def _changed(self) -> None:
        """Avisa a view que qualquer linha pode ter mudado (reagendamento)."""
        last = self.columnCount() - 1
        for t in self._project.walk():
            self.dataChanged.emit(self.index_for_task(t, 0), self.index_for_task(t, last))
        self.set_modified(True)
        self.projectEdited.emit()

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        task = self.task(index)
        if task is None:
            return None
        key = COLUMNS[index.column()][0]

        if role == TaskRole:
            return task
        if role == Qt.DisplayRole:
            return self._display(task, key)
        if role == Qt.EditRole:
            if key in ("start", "finish"):
                dt = task.start if key == "start" else task.finish
                dt = dt or datetime.now()
                return QDate(dt.year, dt.month, dt.day)
            if key == "pct":
                return int(round(task.percent_complete))
            return self._display(task, key)
        if role == Qt.ToolTipRole:
            if key == "preds":
                return ("Ex.: 2;3II+1 dia;5TT-2d\nTI = término-início, II = início-início,\n"
                        "TT = término-término, IT = início-término")
            if key == "resources":
                return "Nomes separados por vírgula. Ex.: Ana, Bruno"
            if key == "notes" and task.has_notes:
                return task.notes[:500]
            if key == "name":
                return task.name
        if role == Qt.FontRole and task.summary:
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.ForegroundRole and key == "name" and task.critical and not task.summary:
            return QBrush(QColor("#b3261e"))
        if role == Qt.TextAlignmentRole:
            if key in ("id", "pct", "notes"):
                return int(Qt.AlignCenter)
            if key == "duration":
                return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def _display(self, task: Task, key: str) -> Any:
        if key == "id":
            return "" if task.id is None else str(task.id)
        if key == "notes":
            return "📝" if task.has_notes else ""
        if key == "name":
            return task.name
        if key == "duration":
            return task.duration
        if key == "start":
            return task.start.strftime(DATE_FMT) if task.start else ""
        if key == "finish":
            return task.finish.strftime(DATE_FMT) if task.finish else ""
        if key == "pct":
            return f"{task.percent_complete:.0f}%"
        if key == "preds":
            parts = []
            for dep in task.predecessors:
                pid = self._uid_to_id.get(dep.predecessor_uid)
                if pid is None:
                    continue
                text = str(pid)
                if dep.type.value != "TI" or dep.lag_days:
                    text += dep.type.value + editing.format_lag(dep.lag_days)
                parts.append(text)
            return ";".join(parts)
        if key == "resources":
            return ", ".join(task.resources)
        return None
