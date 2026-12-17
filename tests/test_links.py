import os
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from projectviewer import editing  # noqa: E402
from projectviewer.model import LinkType, Project  # noqa: E402

MON = datetime(2026, 3, 2, 8)  # segunda-feira


def chain(*durations):
    p = Project(start=MON)
    last = None
    for i, d in enumerate(durations, start=1):
        last = editing.new_task(p, last, name=f"T{i}")
        editing.set_duration(last, d)
    return p, list(p.tasks)


def link(p, task, text):
    task.predecessors = editing.parse_predecessors(p, task, text)
    editing.reschedule(p, [task])


def test_work_calendar_roundtrip():
    fri_end = datetime(2026, 3, 6, 17)
    assert editing.from_work(editing.to_work(fri_end)) == datetime(2026, 3, 9, 8)
    assert editing.from_work(editing.to_work(fri_end), finish=True) == fri_end
    assert editing.finish_for(MON, 0.5) == datetime(2026, 3, 2, 12)
    assert editing.finish_for(datetime(2026, 3, 2, 13), 0.5) == datetime(2026, 3, 2, 17)


def test_link_types_and_lag():
    p, (a, b) = chain(3, 2)                    # A: seg–qua
    link(p, b, "1")                            # TI
    assert (b.start, b.finish) == (datetime(2026, 3, 5, 8), datetime(2026, 3, 6, 17))
    link(p, b, "1TI+2 dias")                   # pula o fim de semana
    assert b.start == datetime(2026, 3, 9, 8)
    link(p, b, "1II+1d")
    assert b.start == datetime(2026, 3, 3, 8)
    link(p, b, "1TT")
    assert b.finish == a.finish
    link(p, b, "1IT")
    assert b.finish == datetime(2026, 3, 2, 8) or b.finish <= a.start
    assert b.predecessors[0].type == LinkType.SF


def test_change_propagates_down_the_chain():
    p, (a, b, c) = chain(2, 2, 2)
    link(p, b, "1")
    link(p, c, "2")
    assert c.start == datetime(2026, 3, 6, 8)
    editing.set_duration(a, 5)
    editing.reschedule(p, [a])
    assert b.start == datetime(2026, 3, 9, 8)
    assert c.start == datetime(2026, 3, 11, 8)
    editing.set_duration(a, 1)                 # encurtar puxa tudo de volta (ASAP)
    editing.reschedule(p, [a])
    assert b.start == datetime(2026, 3, 3, 8)


def test_start_constraint_holds_successor_later():
    p, (a, b) = chain(1, 1)
    editing.set_start(b, datetime(2026, 3, 10))  # "não iniciar antes de" 10/03
    link(p, b, "1")
    assert b.start == datetime(2026, 3, 10, 8)
    editing.set_duration(a, 10)                  # agora o vínculo manda
    editing.reschedule(p, [a])
    assert b.start == datetime(2026, 3, 16, 8)


def test_summary_links_apply_to_children():
    p, (a, b, c) = chain(3, 1, 1)
    editing.indent(p, c)                         # C sob B → B vira resumo
    link(p, b, "1")
    assert c.start == datetime(2026, 3, 5, 8)
    assert b.summary and b.start == c.start


def test_invalid_predecessors():
    p, (a, b, c) = chain(1, 1, 1)
    link(p, b, "1")
    link(p, c, "2")
    with pytest.raises(ValueError, match="circular"):
        editing.parse_predecessors(p, a, "3")
    with pytest.raises(ValueError, match="mesma"):
        editing.parse_predecessors(p, a, "1")
    with pytest.raises(ValueError, match="ID 9"):
        editing.parse_predecessors(p, a, "9")
    with pytest.raises(ValueError, match="inválida"):
        editing.parse_predecessors(p, a, "x2")
    editing.indent(p, c)                         # C sob B
    with pytest.raises(ValueError, match="resumo ou subtarefa"):
        editing.parse_predecessors(p, c, "2")


def test_link_and_unlink_selected():
    p, (a, b, c) = chain(1, 1, 1)
    assert editing.link_tasks(p, [a, b, c]) == 2
    assert c.start == datetime(2026, 3, 4, 8)
    assert editing.format_predecessors(p, c) == "2"
    assert editing.unlink_tasks(p, [b]) == 2    # uma só: remove todos os dela
    assert b.predecessors == [] and c.predecessors == []


def test_model_edits_preds_resources_notes():
    from PySide6.QtWidgets import QApplication

    from projectviewer.ui.task_model import COL, TaskTreeModel, parse_resources

    QApplication.instance() or QApplication([])
    p, (a, b) = chain(3, 1)
    m = TaskTreeModel(p)
    errors = []
    m.editError.connect(errors.append)
    assert m.setData(m.index(1, COL["preds"]), "1TI+1d")
    assert m.index(1, COL["preds"]).data() == "1TI+1 dia"
    assert b.start == datetime(2026, 3, 6, 8)
    assert not m.setData(m.index(1, COL["preds"]), "2")
    assert errors and "mesma" in errors[0]
    assert m.setData(m.index(0, COL["resources"]), "Ana;  bruno, Ana")
    assert a.resources == ["Ana", "bruno"]
    assert m.set_notes(a, "linha 1\nlinha 2")
    assert m.index(0, COL["notes"]).data() == "📝"
    m.undo()
    assert m.project().tasks[0].notes == ""
    assert parse_resources(" , ") == []
