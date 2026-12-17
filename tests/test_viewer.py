import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from projectviewer.io.sample import sample_project  # noqa: E402
from projectviewer.model import LinkType  # noqa: E402


def test_sample_project_structure():
    p = sample_project()
    tasks = list(p.walk())
    assert len(tasks) == 17
    assert [t.id for t in tasks] == list(range(1, 18))
    assert sum(t.milestone for t in tasks) == 2
    assert all(p.task_by_uid(d.predecessor_uid) for t in tasks for d in t.predecessors)
    start, finish = p.date_range()
    assert start < finish


def test_tree_model_columns():
    from PySide6.QtWidgets import QApplication

    from projectviewer.ui.task_model import COL, TaskTreeModel

    QApplication.instance() or QApplication([])
    p = sample_project()
    m = TaskTreeModel(p)
    assert m.rowCount() == len(p.tasks)
    summary = m.index(0, 0)
    child = m.index(1, COL["preds"], summary)  # "Análise de viabilidade"
    assert child.data() == "2"
    assert m.index(0, COL["notes"], summary).data() == "📝"
    assert m.parent(child).row() == 0


def _jvm_available() -> bool:
    try:
        from projectviewer.io.mpxj_reader import ensure_jvm
        ensure_jvm()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _jvm_available(), reason="Java Runtime não disponível")
def test_read_mspdi_roundtrip(tmp_path):
    """Gera um arquivo via MPXJ (MSPDI XML) e lê com o nosso leitor."""
    from java.time import LocalDateTime  # type: ignore
    from org.mpxj import Duration, ProjectFile, Relation, RelationType, TimeUnit  # type: ignore
    from org.mpxj.mspdi import MSPDIWriter  # type: ignore

    from projectviewer.io.mpxj_reader import read_project

    pf = ProjectFile()
    pf.getProjectProperties().setProjectTitle("Teste")
    fase = pf.addTask()
    fase.setName("Fase 1")
    t1 = fase.addTask()
    t1.setName("Tarefa A")
    t1.setStart(LocalDateTime.of(2026, 3, 2, 8, 0))
    t1.setFinish(LocalDateTime.of(2026, 3, 4, 17, 0))
    t1.setDuration(Duration.getInstance(3, TimeUnit.DAYS))
    t1.setNotes("Nota da tarefa A")
    t2 = fase.addTask()
    t2.setName("Marco")
    t2.setStart(LocalDateTime.of(2026, 3, 4, 17, 0))
    t2.setFinish(LocalDateTime.of(2026, 3, 4, 17, 0))
    t2.setDuration(Duration.getInstance(0, TimeUnit.DAYS))
    t2.setMilestone(True)
    t2.addPredecessor(Relation.Builder().predecessorTask(t1).type(RelationType.FINISH_START))

    out = tmp_path / "teste.xml"
    MSPDIWriter().write(pf, str(out))

    project = read_project(out)
    tasks = {t.name: t for t in project.walk()}
    assert tasks["Tarefa A"].notes == "Nota da tarefa A"
    assert tasks["Tarefa A"].parent is tasks["Fase 1"]
    assert tasks["Marco"].milestone
    dep = tasks["Marco"].predecessors[0]
    assert dep.predecessor_uid == tasks["Tarefa A"].uid
    assert dep.type == LinkType.FS
