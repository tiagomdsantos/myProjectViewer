import os
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from projectviewer import editing  # noqa: E402
from projectviewer.model import Project  # noqa: E402


def names(project):
    return [("  " * (t.outline_level - 1)) + t.name for t in project.walk()]


def make(*task_names):
    p = Project(title="t", start=datetime(2026, 3, 2, 8))
    last = None
    for n in task_names:
        last = editing.new_task(p, last, name=n)
    return p


def test_calendar():
    mon = datetime(2026, 3, 2, 8)
    assert editing.finish_for(mon, 5) == datetime(2026, 3, 6, 17)
    assert editing.finish_for(mon, 6) == datetime(2026, 3, 9, 17)  # pula o fim de semana
    assert editing.finish_for(mon, 0) == mon
    assert editing.workdays_between(mon, datetime(2026, 3, 9, 17)) == 6
    assert editing.normalize_start(datetime(2026, 3, 7, 10)) == datetime(2026, 3, 9, 8)
    assert editing.parse_days("3") == 3
    assert editing.parse_days("2,5 dias") == 2.5
    assert editing.parse_days("16h") == 2
    assert editing.parse_days("1 sem") == 5
    assert editing.parse_days("abc") is None


def test_new_task_inserts_below_and_numbers():
    p = make("A", "B")
    a = p.tasks[0]
    editing.new_task(p, a, name="X")
    assert names(p) == ["A", "X", "B"]
    assert [t.id for t in p.walk()] == [1, 2, 3]
    assert len({t.uid for t in p.walk()}) == 3


def test_indent_and_summary_rollup():
    p = make("A", "B", "C")
    a, b, c = p.tasks
    editing.set_duration(b, 3)
    editing.set_start(c, datetime(2026, 3, 10, 8))
    assert not editing.can_indent(p, a)
    assert editing.indent(p, b)
    assert editing.indent(p, c)
    assert names(p) == ["A", "  B", "  C"]
    assert a.summary
    assert a.start == b.start and a.finish == c.finish


def test_indent_takes_children_along():
    p = make("A", "B", "C", "D")
    a, b, c, d = p.tasks
    editing.indent(p, c)           # C sob B
    editing.indent(p, b)           # B (com C) sob A
    assert names(p) == ["A", "  B", "    C", "D"]


def test_outdent_adopts_following_siblings():
    p = make("A", "B", "C", "D")
    a, b, c, d = p.tasks
    for t in (b, c, d):
        editing.indent(p, t)
    assert names(p) == ["A", "  B", "  C", "  D"]
    editing.outdent(p, c)
    assert names(p) == ["A", "  B", "C", "  D"]
    assert not editing.can_outdent(p, a)


def test_outdent_last_child_turns_parent_back_into_task():
    p = make("A", "B")
    a, b = p.tasks
    editing.indent(p, b)
    assert a.summary
    editing.outdent(p, b)
    assert names(p) == ["A", "B"]
    assert not a.summary and a.duration_days is not None


def test_delete_removes_children_and_links():
    p = make("A", "B", "C")
    a, b, c = p.tasks
    editing.indent(p, b)
    from projectviewer.model import Dependency
    c.predecessors.append(Dependency(b.uid))
    sel = editing.delete_task(p, a)
    assert names(p) == ["C"] and sel is c
    assert c.predecessors == []


def test_history_undo_redo():
    p = make("A", "B")
    h = editing.History()
    h.record("Indentar", p)
    editing.indent(p, p.tasks[1])
    p2 = h.undo(p)
    assert names(p2) == ["A", "B"]
    p3 = h.redo(p2)
    assert names(p3) == ["A", "  B"]
    assert p3.tasks[0].children[0].parent is p3.tasks[0]


def test_tab_and_shift_tab_in_view():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from projectviewer.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w._set_project(make("A", "B"), "")
    w.show()
    w._select(w.model.project().tasks[1])
    QTest.keyClick(w.tree, Qt.Key_Tab)
    assert names(w.model.project()) == ["A", "  B"]
    assert w.model.is_modified()
    QTest.keyClick(w.tree, Qt.Key_Backtab, Qt.ShiftModifier)
    assert names(w.model.project()) == ["A", "B"]
    QTest.keyClick(w.tree, Qt.Key_Insert)
    w.tree.closePersistentEditor(w.tree.currentIndex())
    assert names(w.model.project()) == ["A", "B", "Nova tarefa"]
    w.undo()
    assert names(w.model.project()) == ["A", "B"]
    w.model.set_modified(False)
    w.close()


def _jvm():
    try:
        from projectviewer.io.mpxj_reader import ensure_jvm
        ensure_jvm()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _jvm(), reason="Java Runtime não disponível")
def test_save_and_reload_roundtrip(tmp_path):
    from projectviewer.io.mpxj_reader import read_project
    from projectviewer.io.mpxj_writer import write_mspdi
    from projectviewer.io.sample import sample_project

    p = sample_project()
    editing.refresh(p)
    out = tmp_path / "saida.xml"
    write_mspdi(p, out)
    q = read_project(out)
    assert names(q) == names(p)
    for a, b in zip(p.walk(), q.walk()):
        assert (a.start, a.finish, a.milestone, a.notes.strip()) == \
               (b.start, b.finish, b.milestone, b.notes.strip()), a.name
        assert sorted(a.resources) == sorted(b.resources)
        assert len(a.predecessors) == len(b.predecessors)
