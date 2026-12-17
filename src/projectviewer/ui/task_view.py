"""QTreeView de tarefas com atalhos de edição e editores por coluna."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QModelIndex, QStringListModel, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCompleter, QDateEdit, QLineEdit, QSpinBox,
                               QStyledItemDelegate, QTreeView)

from .task_model import COL, TaskRole


class ListCompleter(QCompleter):
    """Completa só o último item de uma lista separada por vírgulas."""

    def splitPath(self, path: str) -> list[str]:
        return [path.split(",")[-1].strip()]

    def pathFromIndex(self, index) -> str:
        text = self.widget().text()
        head = text.rsplit(",", 1)[0] + ", " if "," in text else ""
        return head + super().pathFromIndex(index)


class TaskDelegate(QStyledItemDelegate):
    """Editores: calendário para datas, 0–100 para % concluído e
    autocompletar com os recursos já existentes no projeto."""

    def createEditor(self, parent, option, index: QModelIndex):
        if index.column() == COL["resources"]:
            editor = QLineEdit(parent)
            names = sorted({r for t in index.model().project().walk() for r in t.resources},
                           key=str.lower)
            completer = ListCompleter(QStringListModel(names, editor), editor)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            editor.setCompleter(completer)
            return editor
        if index.column() in (COL["start"], COL["finish"]):
            editor = QDateEdit(parent)
            editor.setCalendarPopup(True)
            editor.setDisplayFormat("dd/MM/yyyy")
            return editor
        if index.column() == COL["pct"]:
            editor = QSpinBox(parent)
            editor.setRange(0, 100)
            editor.setSuffix("%")
            return editor
        return super().createEditor(parent, option, index)


class TaskTreeView(QTreeView):
    indentRequested = Signal()
    outdentRequested = Signal()
    insertRequested = Signal()
    deleteRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(TaskDelegate(self))
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                             | QAbstractItemView.AnyKeyPressed)
        self._collapsed: set[int] = set()

    # Preserva o que estava recolhido quando o modelo é reiniciado (edições).
    def setModel(self, model) -> None:
        super().setModel(model)
        model.modelAboutToBeReset.connect(self._remember_collapsed)
        model.modelReset.connect(self._restore_collapsed)

    def forget_collapsed(self) -> None:
        self._collapsed.clear()

    def _remember_collapsed(self) -> None:
        model = self.model()
        self._collapsed = {t.uid for t in model.project().walk()
                           if t.children and not self.isExpanded(model.index_for_task(t))}

    def _restore_collapsed(self) -> None:
        model = self.model()
        self.expandAll()
        for t in model.project().walk():
            if t.uid in self._collapsed:
                self.collapse(model.index_for_task(t))

    def current_task(self):
        return self.currentIndex().data(TaskRole)

    # Tab/Shift+Tab precisam ser capturados antes da troca de foco do Qt.
    def event(self, event) -> bool:
        if event.type() == QEvent.KeyPress and self.state() != QAbstractItemView.EditingState:
            key, mods = event.key(), event.modifiers()
            if key == Qt.Key_Tab and not (mods & Qt.ControlModifier):
                self.indentRequested.emit()
                return True
            if key == Qt.Key_Backtab:
                self.outdentRequested.emit()
                return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Insert:
            self.insertRequested.emit()
        elif event.key() == Qt.Key_Delete:
            self.deleteRequested.emit()
        else:
            super().keyPressEvent(event)
