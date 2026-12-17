"""Janela principal: tabela de tarefas + Gantt lado a lado e painel de notas."""
from __future__ import annotations

import html
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QModelIndex, QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDockWidget, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QScrollBar, QPlainTextEdit, QSplitter, QToolBar,
                               QVBoxLayout,
                               QWidget)

from .. import APP_NAME, __version__
from .. import editing
from ..io.mpxj_reader import SUPPORTED_EXTENSIONS, JavaNotFoundError, ReadError, read_project
from ..io.mpxj_writer import write_mspdi
from ..io.sample import sample_project
from ..model import Project, Task
from .gantt_view import GanttView
from .task_model import COL, TaskRole, TaskTreeModel
from .task_view import TaskTreeView

HEADER_HEIGHT = 44
FILE_FILTER = "Arquivos de projeto (*.mpp *.mpt *.mpx *.xml);;Todos os arquivos (*)"
SAVE_FILTER = "XML do MS Project (*.xml)"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings("projectviewer", "projectviewer")
        self.resize(1400, 800)
        self.setAcceptDrops(True)
        self._path = ""  # arquivo de origem do projeto aberto

        # --- tabela de tarefas --------------------------------------------
        self.model = TaskTreeModel()
        self.model.modifiedChanged.connect(lambda _: self._update_title())
        self.model.projectEdited.connect(self._on_project_edited)
        self.model.editError.connect(
            lambda msg: QMessageBox.warning(self, "Edição não aplicada", msg))
        self.tree = TaskTreeView()
        self.tree.setModel(self.model)
        self.tree.indentRequested.connect(self.indent_task)
        self.tree.outdentRequested.connect(self.outdent_task)
        self.tree.insertRequested.connect(self.insert_task)
        self.tree.deleteRequested.connect(self.delete_task)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        # seleção múltipla (Ctrl/Shift + clique) para vincular várias tarefas
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setTreePosition(COL["name"])
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.tree.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.tree.header()
        header.setFixedHeight(HEADER_HEIGHT)
        header.setStretchLastSection(False)
        header.setDefaultAlignment(Qt.AlignCenter)
        widths = {"id": 40, "notes": 30, "name": 280, "duration": 70, "start": 72,
                  "finish": 72, "pct": 60, "preds": 90, "resources": 140}
        for key, width in widths.items():
            self.tree.setColumnWidth(COL[key], width)
        header.setSectionResizeMode(COL["notes"], QHeaderView.Fixed)

        # --- gantt ----------------------------------------------------------
        self.gantt = GanttView(self.tree)
        self.gantt.taskClicked.connect(self._on_gantt_clicked)
        self.tree.verticalScrollBar().rangeChanged.connect(lambda *_: self.gantt.viewport().update())

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.tree)
        self.splitter.addWidget(self.gantt)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([620, 780])
        # A barra vertical da árvore fica oculta; uma barra espelho à direita
        # do Gantt controla a rolagem das duas áreas.
        container = QWidget()
        lay = QHBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.splitter)
        lay.addWidget(_mirror_scrollbar(self.tree.verticalScrollBar()))
        self.setCentralWidget(container)

        # --- painel de notas -------------------------------------------------
        # Cabeçalho com os dados da tarefa + texto das notas, editável. A nota
        # é gravada ao sair do campo, ao trocar de tarefa ou ao salvar.
        self.notes_header = QLabel()
        self.notes_header.setTextFormat(Qt.RichText)
        self.notes_header.setWordWrap(True)
        self.notes_header.setContentsMargins(4, 4, 4, 0)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Escreva aqui as notas da tarefa...")
        self.notes.installEventFilter(self)
        self._notes_task: Optional[Task] = None
        panel = QWidget()
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(2)
        panel_layout.addWidget(self.notes_header)
        panel_layout.addWidget(self.notes, 1)
        self.notes_dock = QDockWidget("Notas da tarefa", self)
        self.notes_dock.setObjectName("notes_dock")
        self.notes_dock.setWidget(panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.notes_dock)
        self.resizeDocks([self.notes_dock], [200], Qt.Vertical)

        self.tree.selectionModel().currentRowChanged.connect(self._on_current_changed)
        self.tree.selectionModel().selectionChanged.connect(lambda *_: self.gantt.viewport().update())
        self.tree.doubleClicked.connect(self._on_tree_double_clicked)

        self._build_actions()
        self._build_menus_and_toolbar()
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.zoom_label = QLabel()
        self.statusBar().addPermanentWidget(self.zoom_label)
        self.gantt.zoomChanged.connect(self._update_zoom_label)
        self._update_zoom_label(self.gantt.zoom())

        geometry = self.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        state = self.settings.value("windowState")
        if state is not None:
            self.restoreState(state)

        self._set_project(Project(), "")
        self._show_notes(None)

    # ------------------------------------------------------------------ UI
    def _build_actions(self) -> None:
        def act(text, slot, shortcut=None, checkable=False, checked=False):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setCheckable(checkable)
            if checkable:
                a.setChecked(checked)
                a.toggled.connect(slot)
            else:
                a.triggered.connect(slot)
            return a

        self.act_new = act("&Novo projeto", self.new_project, QKeySequence.New)
        self.act_open = act("&Abrir...", self.open_dialog, QKeySequence.Open)
        self.act_save = act("&Salvar", self.save, QKeySequence.Save)
        self.act_save_as = act("Salvar &como...", self.save_as, QKeySequence.SaveAs)
        self.act_undo = act("&Desfazer", self.undo, QKeySequence.Undo)
        self.act_redo = act("&Refazer", self.redo, QKeySequence.Redo)
        # Os atalhos abaixo valem só na tabela (Tab, Insert e Delete têm outros
        # usos em campos de texto); por isso aparecem só como dica no menu.
        self.act_insert = act("&Nova tarefa\tInsert", self.insert_task)
        self.act_milestone_new = act("Novo &marco", lambda: self.insert_task(milestone=True),
                                     "Ctrl+Shift+M")
        self.act_delete = act("&Excluir tarefa\tDelete", self.delete_task)
        self.act_indent = act("&Indentar (rebaixar)\tTab", self.indent_task)
        self.act_outdent = act("Rec&uar (promover)\tShift+Tab", self.outdent_task)
        self.act_toggle_milestone = act("Converter em marco / tarefa", self.toggle_milestone)
        self.act_link = act("&Vincular tarefas selecionadas", self.link_tasks, "Ctrl+F2")
        self.act_unlink = act("Desvi&ncular tarefas", self.unlink_tasks, "Ctrl+Shift+F2")
        self.act_reschedule = act("Reagendar projeto inteiro", self.reschedule_all, "F9")
        self.act_rename = act("Renomear tarefa\tF2", self._edit_name)
        self.act_sample = act("Abrir projeto de &exemplo", self.open_sample)
        self.act_quit = act("&Sair", self.close, QKeySequence.Quit)
        self.act_zoom_in = act("Aproximar", self.gantt.zoom_in, QKeySequence.ZoomIn)
        self.act_zoom_out = act("Afastar", self.gantt.zoom_out, QKeySequence.ZoomOut)
        self.act_days = act("Escala: dias", lambda: self.gantt.set_zoom(30))
        self.act_weeks = act("Escala: semanas", lambda: self.gantt.set_zoom(8))
        self.act_months = act("Escala: meses", lambda: self.gantt.set_zoom(2))
        self.act_today = act("Ir para &hoje", lambda: self.gantt.scroll_to_date(date.today()), "Ctrl+T")
        self.act_goto_task = act("Rolar até a &tarefa", self._scroll_to_current, "Ctrl+Shift+T")
        self.act_follow = act("&Acompanhar tarefa selecionada", self._toggle_follow,
                              checkable=True,
                              checked=self.settings.value("followSelection", True, type=bool))
        self.act_expand = act("&Expandir tudo", self.tree.expandAll)
        self.act_collapse = act("&Recolher tudo", self.tree.collapseAll)
        self.act_links = act("Mostrar vínculos", self._toggle_links, checkable=True, checked=True)
        self.act_notes = self.notes_dock.toggleViewAction()
        self.act_notes.setText("Painel de &notas")
        self.act_notes.setShortcut(QKeySequence("F4"))
        self.act_find = act("&Localizar tarefa", self._focus_search, QKeySequence.Find)
        self.act_about = act("&Sobre", self._about)

    def _build_menus_and_toolbar(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&Arquivo")
        m.addAction(self.act_new)
        m.addAction(self.act_open)
        self.recent_menu = m.addMenu("Abertos &recentemente")
        self._refresh_recent_menu()
        m.addAction(self.act_sample)
        m.addSeparator()
        m.addAction(self.act_save)
        m.addAction(self.act_save_as)
        m.addSeparator()
        m.addAction(self.act_quit)

        m = mb.addMenu("E&ditar")
        for a in (self.act_undo, self.act_redo, None, self.act_insert, self.act_milestone_new,
                  self.act_delete, None, self.act_indent, self.act_outdent, None,
                  self.act_rename, self.act_toggle_milestone, None,
                  self.act_link, self.act_unlink, self.act_reschedule):
            m.addSeparator() if a is None else m.addAction(a)

        m = mb.addMenu("&Exibir")
        for a in (self.act_zoom_in, self.act_zoom_out, None, self.act_days, self.act_weeks,
                  self.act_months, None, self.act_today, self.act_goto_task, self.act_follow, None,
                  self.act_expand, self.act_collapse, None, self.act_links, self.act_notes,
                  None, self.act_find):
            m.addSeparator() if a is None else m.addAction(a)

        m = mb.addMenu("Aj&uda")
        m.addAction(self.act_about)

        tb = QToolBar("Principal")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        self.addToolBar(tb)
        tb.addAction(self.act_open)
        tb.addAction(self.act_save)
        tb.addSeparator()
        for a in (self.act_undo, self.act_redo):
            tb.addAction(a)
        tb.addSeparator()
        self.act_insert_tb = QAction("+ Tarefa", self)
        self.act_insert_tb.setToolTip("Nova tarefa (Insert)")
        self.act_insert_tb.triggered.connect(self.insert_task)
        self.act_milestone_tb = QAction("+ Marco", self)
        self.act_milestone_tb.setToolTip("Novo marco (Ctrl+Shift+M)")
        self.act_milestone_tb.triggered.connect(lambda: self.insert_task(milestone=True))
        self.act_outdent_tb = QAction("◀ Recuar", self)
        self.act_outdent_tb.setToolTip("Recuar / promover (Shift+Tab)")
        self.act_outdent_tb.triggered.connect(self.outdent_task)
        self.act_indent_tb = QAction("Indentar ▶", self)
        self.act_indent_tb.setToolTip("Indentar / rebaixar (Tab)")
        self.act_indent_tb.triggered.connect(self.indent_task)
        for a in (self.act_insert_tb, self.act_milestone_tb, self.act_outdent_tb,
                  self.act_indent_tb):
            tb.addAction(a)
        tb.addSeparator()
        for a in (self.act_zoom_out, self.act_zoom_in, self.act_days, self.act_weeks,
                  self.act_months, self.act_today):
            tb.addAction(a)
        tb.addSeparator()
        tb.addAction(self.act_expand)
        tb.addAction(self.act_collapse)
        tb.addSeparator()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Localizar tarefa (Enter = próxima)")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.returnPressed.connect(self._find_next)
        tb.addWidget(self.search)

    # ------------------------------------------------------------ arquivos
    def open_dialog(self) -> None:
        start_dir = str(self.settings.value("lastDir", str(Path.home())))
        path, _ = QFileDialog.getOpenFileName(self, "Abrir projeto", start_dir, FILE_FILTER)
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> bool:
        if not self._confirm_discard():
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.status.setText(f"Lendo {path}...")
        QApplication.processEvents()
        try:
            project = read_project(path)
        except JavaNotFoundError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(
                self, "Java não encontrado",
                f"{exc}\n\nO leitor de arquivos .mpp (MPXJ) roda sobre Java. "
                "No Linux: sudo apt install openjdk-17-jre\n"
                "No Windows/macOS: instale o Eclipse Temurin (adoptium.net).")
            self.status.setText("")
            return False
        except (ReadError, Exception) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Erro ao abrir arquivo", str(exc))
            self.status.setText("")
            return False
        QApplication.restoreOverrideCursor()
        self.settings.setValue("lastDir", str(Path(path).parent))
        self._add_recent(path)
        self._set_project(project, path)
        return True

    def open_sample(self) -> None:
        if self._confirm_discard():
            self._set_project(sample_project(), "")

    def new_project(self) -> None:
        if self._confirm_discard():
            self._set_project(Project(title="Novo projeto"), "")
            self.insert_task()

    def save(self) -> bool:
        self._commit_notes()
        if self._path.lower().endswith(".xml"):
            return self._write(self._path)
        return self.save_as()

    def save_as(self) -> bool:
        base = Path(self._path) if self._path else \
            Path(str(self.settings.value("lastDir", str(Path.home())))) / (
                self.model.project().title or "projeto")
        suggested = str(base.with_suffix(".xml"))
        path, _ = QFileDialog.getSaveFileName(self, "Salvar como XML do MS Project",
                                              suggested, SAVE_FILTER)
        if not path:
            return False
        if not path.lower().endswith(".xml"):
            path += ".xml"
        return self._write(path)

    def _write(self, path: str) -> bool:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            write_mspdi(self.model.project(), path)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Erro ao salvar", str(exc))
            return False
        QApplication.restoreOverrideCursor()
        self._path = path
        self.model.project().file_path = path
        self.settings.setValue("lastDir", str(Path(path).parent))
        self._add_recent(path)
        self.model.set_modified(False)
        self._update_title()
        self.statusBar().showMessage(f"Salvo em {path}", 4000)
        return True

    def _confirm_discard(self) -> bool:
        """Pergunta o que fazer com alterações não salvas. False = cancelar."""
        self._commit_notes()
        if not self.model.is_modified():
            return True
        answer = QMessageBox.question(
            self, "Alterações não salvas",
            "O projeto tem alterações que não foram salvas. Deseja salvá-las?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save()
        return answer == QMessageBox.Discard

    def _set_project(self, project: Project, path: str) -> None:
        self._path = path
        self.model.set_project(project)
        self.tree.forget_collapsed()
        self.tree.expandAll()
        self.gantt.reset_range()
        self._update_title()
        self._update_status()
        if project.tasks:
            self._position_on_open(project)
        else:
            self._show_notes(None)

    def _update_title(self) -> None:
        project = self.model.project()
        name = Path(self._path).name if self._path else project.title
        star = "*" if self.model.is_modified() else ""
        self.setWindowTitle(f"{star}{name} — {APP_NAME}" if name else APP_NAME)
        self.act_undo.setEnabled(self.model.history.can_undo())
        self.act_redo.setEnabled(self.model.history.can_redo())
        self.act_undo.setText(f"&Desfazer {self.model.history.undo_label().lower()}".strip())
        self.act_redo.setText(f"&Refazer {self.model.history.redo_label().lower()}".strip())

    def _update_status(self) -> None:
        project = self.model.project()
        count = sum(1 for _ in project.walk())
        if not count:
            self.status.setText("Abra um arquivo .mpp (Ctrl+O), arraste-o para a janela "
                                "ou crie um projeto novo (Ctrl+N).")
            return
        start, finish = project.date_range()
        period = f"  |  {start:%d/%m/%Y} → {finish:%d/%m/%Y}" if start and finish else ""
        with_notes = sum(1 for t in project.walk() if t.has_notes)
        self.status.setText(f"{project.title}  |  {count} tarefas, {with_notes} com notas{period}")

    # ------------------------------------------------------------- edição
    def _select(self, task: Optional[Task], edit_name: bool = False) -> None:
        if task is None:  # ex.: desfez a criação da tarefa que estava selecionada
            tasks = self.model.project().tasks
            if not tasks:
                self._show_notes(None)
                return
            task = tasks[0]
        idx = self.model.index_for_task(task)
        self.tree.setCurrentIndex(idx)
        self.tree.scrollTo(idx)
        self.tree.setFocus()
        if edit_name:
            self.tree.edit(idx.siblingAtColumn(COL["name"]))

    def _current(self) -> Optional[Task]:
        return self.tree.current_task()

    def insert_task(self, milestone: bool = False) -> None:
        current = self._current()
        label = "Novo marco" if milestone else "Nova tarefa"
        task = self.model.run(label, lambda p: editing.new_task(p, current, milestone=milestone))
        self._select(task, edit_name=True)

    def delete_task(self) -> None:
        current = self._current()
        if current is None:
            return
        if current.children:
            answer = QMessageBox.question(
                self, "Excluir tarefa",
                f"'{current.name}' tem {sum(1 for _ in current.walk())} subtarefa(s), "
                "que também serão excluídas. Continuar?")
            if answer != QMessageBox.Yes:
                return
        uid = current.uid
        nxt = self.model.run("Excluir tarefa",
                             lambda p: editing.delete_task(p, p.task_by_uid(uid)))
        if nxt is not None:
            self._select(nxt)
        else:
            self._show_notes(None)

    def indent_task(self) -> None:
        self._structure_edit("Indentar", editing.can_indent, editing.indent,
                             "A primeira tarefa de um grupo não pode ser indentada.")

    def outdent_task(self) -> None:
        self._structure_edit("Recuar", editing.can_outdent, editing.outdent,
                             "A tarefa já está no nível mais alto.")

    def _structure_edit(self, label, can, fn, message) -> None:
        current = self._current()
        if current is None:
            return
        project = self.model.project()
        if not can(project, current):
            self.statusBar().showMessage(message, 3000)
            return
        # vínculos herdados do resumo mudam: reagenda a tarefa movida
        self.model.run(label, lambda p: (fn(p, current), editing.reschedule(p, [current])))
        self._select(current)

    def toggle_milestone(self) -> None:
        current = self._current()
        if current is None or current.summary:
            return
        on = not current.milestone
        self.model.run("Converter em marco" if on else "Converter em tarefa",
                       lambda p: (editing.set_milestone(current, on),
                                  editing.reschedule(p, [current])))
        self._select(current)

    def _selected_tasks(self) -> list[Task]:
        """Tarefas selecionadas, na ordem em que aparecem no cronograma."""
        rows = {i.data(TaskRole).uid for i in self.tree.selectionModel().selectedRows(0)}
        return [t for t in self.model.project().walk() if t.uid in rows]

    def link_tasks(self) -> None:
        tasks = self._selected_tasks()
        if len(tasks) < 2:
            self.statusBar().showMessage(
                "Selecione duas ou mais tarefas (Ctrl ou Shift + clique) para vincular.", 4000)
            return
        current = self._current()
        uids = [t.uid for t in tasks]
        n = self.model.run("Vincular tarefas", lambda p: editing.link_tasks(
            p, [p.task_by_uid(u) for u in uids]))
        self._select(current)
        self.statusBar().showMessage(f"{n} vínculo(s) criado(s).", 3000)

    def unlink_tasks(self) -> None:
        tasks = self._selected_tasks()
        if not tasks:
            return
        current = self._current()
        uids = [t.uid for t in tasks]
        n = self.model.run("Desvincular tarefas", lambda p: editing.unlink_tasks(
            p, [p.task_by_uid(u) for u in uids]))
        self._select(current)
        self.statusBar().showMessage(f"{n} vínculo(s) removido(s).", 3000)

    def reschedule_all(self) -> None:
        current = self._current()
        self.model.run("Reagendar projeto", lambda p: editing.reschedule(p))
        self._select(current)

    def _edit_name(self) -> None:
        idx = self.tree.currentIndex()
        if idx.isValid():
            self.tree.edit(idx.siblingAtColumn(COL["name"]))

    def undo(self) -> None:
        uid = getattr(self._current(), "uid", None)
        if self.model.undo():
            self._select(self.model.project().task_by_uid(uid) if uid else None)

    def redo(self) -> None:
        uid = getattr(self._current(), "uid", None)
        if self.model.redo():
            self._select(self.model.project().task_by_uid(uid) if uid else None)

    def _on_project_edited(self) -> None:
        self.gantt.update_range()
        self._update_title()
        self._update_status()
        self._show_notes(self._current())

    def _recent_files(self) -> list[str]:
        value = self.settings.value("recent", [])
        if isinstance(value, str):
            value = [value]
        return [v for v in (value or []) if Path(v).is_file()]

    def _add_recent(self, path: str) -> None:
        files = [path] + [f for f in self._recent_files() if f != path]
        self.settings.setValue("recent", files[:10])
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        self.recent_menu.clear()
        files = self._recent_files()
        for f in files:
            self.recent_menu.addAction(f, lambda f=f: self.open_file(f))
        self.recent_menu.setEnabled(bool(files))

    # ------------------------------------------------------------ eventos
    def _position_on_open(self, project: Project) -> None:
        """Ao abrir: se o projeto está em andamento, vai para hoje e seleciona
        a primeira tarefa em execução; senão, seleciona a primeira tarefa."""
        now = datetime.now()
        start, finish = project.date_range()
        current = None
        if start and finish and start <= now <= finish:
            self.gantt.scroll_to_date(now.date())
            current = next((t for t in project.walk() if not t.summary and t.start
                            and t.start <= now <= (t.finish or t.start)), None)
        if current is None:
            current = project.tasks[0]
            if not (start and finish and start <= now <= finish):
                self.gantt.scroll_to_task(current, force=True)
        idx = self.model.index_for_task(current)
        self.tree.setCurrentIndex(idx)
        self.tree.scrollTo(idx, QAbstractItemView.PositionAtCenter)

    def _on_current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        self._commit_notes()  # nota da tarefa anterior
        task = current.data(TaskRole) if current.isValid() else None
        self._show_notes(task)
        if task is not None and self.act_follow.isChecked():
            self.gantt.scroll_to_task(task)
        self.gantt.viewport().update()

    def _toggle_follow(self, on: bool) -> None:
        self.settings.setValue("followSelection", on)
        if on:
            self._scroll_to_current()

    def _on_gantt_clicked(self, index: QModelIndex) -> None:
        self.tree.setCurrentIndex(index)

    def _on_tree_double_clicked(self, index: QModelIndex) -> None:
        task = index.data(TaskRole)
        if task:
            self.gantt.scroll_to_task(task, force=True)

    def _scroll_to_current(self) -> None:
        task = self.tree.currentIndex().data(TaskRole)
        if task:
            self.gantt.scroll_to_task(task, force=True)

    def _toggle_links(self, on: bool) -> None:
        self.gantt.show_links = on
        self.gantt.viewport().update()

    def _update_zoom_label(self, ppd: float) -> None:
        self.zoom_label.setText(f"Zoom: {ppd:.1f} px/dia   (Ctrl + roda do mouse)")

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _find_next(self) -> None:
        text = self.search.text().strip().lower()
        if not text:
            return
        tasks = list(self.model.project().walk())
        current: Optional[Task] = self.tree.currentIndex().data(TaskRole)
        start = tasks.index(current) + 1 if current in tasks else 0
        for task in tasks[start:] + tasks[:start]:
            if text in task.name.lower() or text in task.notes.lower():
                idx = self.model.index_for_task(task)
                self.tree.scrollTo(idx)
                self.tree.setCurrentIndex(idx)
                self.gantt.scroll_to_task(task)
                return
        self.statusBar().showMessage(f"Nenhuma tarefa encontrada para '{text}'", 3000)

    def _show_notes(self, task: Optional[Task]) -> None:
        self._notes_task = task
        self.notes.setEnabled(task is not None)
        if task is None:
            self.notes_header.setText("<i>Selecione uma tarefa para ver as notas.</i>")
            self.notes.setPlainText("")
            return
        fmt = "%d/%m/%Y %H:%M"
        info = []
        if task.start:
            info.append(f"Início: {task.start.strftime(fmt)}")
        if task.finish:
            info.append(f"Término: {task.finish.strftime(fmt)}")
        if task.duration:
            info.append(f"Duração: {task.duration}")
        info.append(f"{task.percent_complete:.0f}% concluído")
        if task.resources:
            info.append("Recursos: " + ", ".join(task.resources))
        kind = " (marco)" if task.milestone else " (resumo)" if task.summary else ""
        self.notes_header.setText(
            f"<b>{task.id or ''} – {html.escape(task.name)}{kind}</b><br>"
            f"<span style='color:gray'>{html.escape('  |  '.join(info))}</span>")
        # não reescreve o texto enquanto o usuário digita (evita pular o cursor)
        if self.notes.toPlainText() != task.notes:
            self.notes.setPlainText(task.notes)

    def _about(self) -> None:
        QMessageBox.about(
            self, f"Sobre o {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>Visualizador de cronogramas do MS Project "
            "(.mpp, .mpx, .xml).<br><br>Leitura de arquivos via "
            "<a href='https://www.mpxj.org'>MPXJ</a>. Interface em Qt (PySide6).")

    # drag & drop
    def dragEnterEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(SUPPORTED_EXTENSIONS):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        self.open_file(event.mimeData().urls()[0].toLocalFile())

    def eventFilter(self, obj, event) -> bool:
        if obj is self.notes and event.type() == QEvent.FocusOut:
            self._commit_notes()
        return super().eventFilter(obj, event)

    def _commit_notes(self) -> None:
        """Grava no projeto o texto do painel de notas, se mudou."""
        task = self._notes_task
        if task is None or not any(t is task for t in self.model.project().walk()):
            return
        text = self.notes.toPlainText()
        if text != task.notes:
            self.model.set_notes(task, text)

    def closeEvent(self, event) -> None:
        self._commit_notes()
        if not self._confirm_discard():
            event.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("windowState", self.saveState())
        super().closeEvent(event)


def _mirror_scrollbar(source: QScrollBar) -> QScrollBar:
    """Cria uma barra vertical visível que espelha ``source``."""
    bar = QScrollBar(Qt.Vertical)

    def sync_range(lo: int, hi: int) -> None:
        bar.setRange(lo, hi)
        bar.setPageStep(source.pageStep())
        bar.setSingleStep(source.singleStep())

    source.rangeChanged.connect(sync_range)
    source.valueChanged.connect(bar.setValue)
    bar.valueChanged.connect(source.setValue)
    sync_range(source.minimum(), source.maximum())
    return bar
