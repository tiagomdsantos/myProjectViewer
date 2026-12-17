"""Operações de edição do cronograma, independentes da interface.

Regras seguem o comportamento do MS Project:
- *Indentar* (Tab): a tarefa vira subtarefa da tarefa imediatamente acima no
  mesmo nível, levando junto as próprias subtarefas.
- *Recuar* (Shift+Tab): a tarefa sobe um nível e passa a ficar logo após o
  antigo pai; as tarefas irmãs que vinham abaixo dela viram suas subtarefas.
- Tarefas com subtarefas viram *resumo*: datas, duração e % concluído são
  calculados a partir das subtarefas.

Calendário simplificado: segunda a sexta, 08h–17h (8 h úteis por dia).
"""
from __future__ import annotations

import copy
import math
import re
from datetime import date, datetime, time, timedelta
from typing import Optional

from .model import Project, Task

DAY_START = time(8, 0)
DAY_END = time(17, 0)


# --------------------------------------------------------------- calendário
def is_workday(d: date) -> bool:
    return d.weekday() < 5


def next_workday(d: date) -> date:
    while not is_workday(d):
        d += timedelta(days=1)
    return d


def add_workdays(d: date, n: int) -> date:
    """Avança ``n`` dias úteis a partir de ``d`` (que deve ser útil)."""
    while n > 0:
        d += timedelta(days=1)
        if is_workday(d):
            n -= 1
    return d


def normalize_start(dt: datetime) -> datetime:
    """Leva o início para o começo de um dia útil."""
    return datetime.combine(next_workday(dt.date()), DAY_START)


def finish_for(start: datetime, days: float) -> datetime:
    """Término de uma tarefa que começa em ``start`` e dura ``days`` dias úteis."""
    if days <= 0:
        return start
    whole = math.ceil(days)
    end_date = add_workdays(start.date(), whole - 1)
    frac = days - (whole - 1)  # parte do último dia (0 < frac <= 1)
    end_time = DAY_END if frac >= 1 else time(8 + int(frac * 8) + (1 if frac * 8 > 4 else 0))
    return datetime.combine(end_date, end_time)


def workdays_between(start: datetime, finish: datetime) -> float:
    """Dias úteis de ``start`` até ``finish`` (inclusive), em dias inteiros."""
    if finish <= start:
        return 0.0
    d, n = start.date(), 0
    while d <= finish.date():
        if is_workday(d):
            n += 1
        d += timedelta(days=1)
    return float(n)


def format_days(days: Optional[float]) -> str:
    if days is None:
        return ""
    unit = "dia" if days == 1 else "dias"
    return f"{days:g} {unit}".replace(".", ",")


def parse_days(text: str) -> Optional[float]:
    """Aceita "3", "3d", "3 dias", "2,5", "16h", "1 sem"."""
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*([a-zA-Zçã]*)\s*", text or "")
    if not m:
        return None
    value = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    if unit in ("", "d", "dia", "dias"):
        return value
    if unit in ("h", "hr", "hora", "horas"):
        return value / 8
    if unit in ("s", "sem", "semana", "semanas"):
        return value * 5
    if unit in ("m", "min", "minuto", "minutos"):
        return value / 480
    return None


def set_duration(task: Task, days: float) -> None:
    days = max(0.0, days)
    task.duration_days = days
    task.duration = format_days(days)
    if task.start is not None:
        task.finish = finish_for(task.start, days)
    task.milestone = days == 0


def set_start(task: Task, start: datetime) -> None:
    task.start = normalize_start(start)
    days = task.duration_days
    if days is None:
        days = workdays_between(task.start, task.finish) if task.finish else 1.0
    set_duration(task, days)


def set_finish(task: Task, finish: datetime) -> None:
    if task.start is None:
        task.start = normalize_start(finish)
    finish = datetime.combine(finish.date(), DAY_END)
    if finish < task.start:
        finish = task.start
    set_duration(task, workdays_between(task.start, finish))


def set_milestone(task: Task, on: bool) -> None:
    if on:
        set_duration(task, 0)
    else:
        set_duration(task, task.duration_days or 1)
        task.milestone = False


# ----------------------------------------------------------------- estrutura
def siblings(project: Project, task: Task) -> list[Task]:
    return task.parent.children if task.parent else project.tasks


def _detach(project: Project, task: Task) -> None:
    siblings(project, task).remove(task)


def _insert(project: Project, parent: Optional[Task], pos: int, task: Task) -> None:
    task.parent = parent
    (parent.children if parent else project.tasks).insert(pos, task)


def next_uid(project: Project) -> int:
    return max((t.uid for t in project.walk()), default=0) + 1


def new_task(project: Project, after: Optional[Task] = None, milestone: bool = False,
             name: str = "") -> Task:
    """Cria uma tarefa logo abaixo de ``after`` (no mesmo nível) ou no fim."""
    if after is not None:
        ref_start = after.start
        parent, pos = after.parent, siblings(project, after).index(after) + 1
    else:
        last = list(project.walk())[-1] if project.tasks else None
        ref_start = last.start if last else None
        parent, pos = None, len(project.tasks)
    start = normalize_start(ref_start or project.start or datetime.now())
    task = Task(uid=next_uid(project), id=None,
                name=name or ("Novo marco" if milestone else "Nova tarefa"), start=start)
    set_duration(task, 0 if milestone else 1)
    _insert(project, parent, pos, task)
    refresh(project)
    return task


def delete_task(project: Project, task: Task) -> Optional[Task]:
    """Exclui a tarefa (e subtarefas). Devolve a tarefa que deve ficar selecionada."""
    sibs = siblings(project, task)
    i = sibs.index(task)
    removed = {task.uid} | {t.uid for t in task.walk()}
    _detach(project, task)
    for t in project.walk():
        t.predecessors = [d for d in t.predecessors if d.predecessor_uid not in removed]
    refresh(project)
    if sibs:
        return sibs[min(i, len(sibs) - 1)]
    return task.parent


def can_indent(project: Project, task: Task) -> bool:
    return siblings(project, task).index(task) > 0


def indent(project: Project, task: Task) -> bool:
    sibs = siblings(project, task)
    i = sibs.index(task)
    if i == 0:
        return False
    new_parent = sibs[i - 1]
    _detach(project, task)
    _insert(project, new_parent, len(new_parent.children), task)
    refresh(project)
    return True


def can_outdent(project: Project, task: Task) -> bool:
    return task.parent is not None


def outdent(project: Project, task: Task) -> bool:
    parent = task.parent
    if parent is None:
        return False
    i = parent.children.index(task)
    followers = parent.children[i + 1:]
    del parent.children[i:]
    for f in followers:  # irmãs abaixo viram subtarefas, como no MS Project
        f.parent = task
        task.children.append(f)
    grand = siblings(project, parent)
    _insert(project, parent.parent, grand.index(parent) + 1, task)
    refresh(project)
    return True


# --------------------------------------------------------------- recálculo
def _recalc_summary(task: Task) -> None:
    for child in task.children:
        if child.children:
            _recalc_summary(child)
    if not task.children:
        if task.summary:  # perdeu as subtarefas: volta a ser tarefa comum
            task.summary = False
            if task.duration_days is None and task.start and task.finish:
                task.duration_days = workdays_between(task.start, task.finish)
        return
    task.summary = True
    task.milestone = False
    starts = [c.start for c in task.children if c.start]
    finishes = [c.finish or c.start for c in task.children if c.start]
    if not starts:
        return
    start, finish = min(starts), max(finishes)
    if (start, finish) != (task.start, task.finish) or task.duration_days is None:
        task.start, task.finish = start, finish
        task.duration_days = workdays_between(start, finish)
        task.duration = format_days(task.duration_days)
    weights = [(c.duration_days or 0, c.percent_complete) for c in task.children]
    total = sum(w for w, _ in weights)
    if total:
        task.percent_complete = round(sum(w * p for w, p in weights) / total)


def refresh(project: Project) -> None:
    """Recalcula resumos e renumera os IDs na ordem do esboço."""
    for t in project.tasks:
        _recalc_summary(t)
    for n, t in enumerate(project.walk(), start=1):
        t.id = n


# ------------------------------------------------------------------ desfazer
class History:
    """Desfazer/refazer por instantâneos do projeto inteiro."""

    def __init__(self, limit: int = 100):
        self._undo: list[tuple[str, Project]] = []
        self._redo: list[tuple[str, Project]] = []
        self._limit = limit

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def record(self, label: str, project: Project) -> None:
        """Chame *antes* de alterar o projeto."""
        self._undo.append((label, copy.deepcopy(project)))
        del self._undo[:-self._limit]
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo_label(self) -> str:
        return self._undo[-1][0] if self._undo else ""

    def redo_label(self) -> str:
        return self._redo[-1][0] if self._redo else ""

    def undo(self, current: Project) -> Optional[Project]:
        if not self._undo:
            return None
        label, snapshot = self._undo.pop()
        self._redo.append((label, copy.deepcopy(current)))
        return snapshot

    def redo(self, current: Project) -> Optional[Project]:
        if not self._redo:
            return None
        label, snapshot = self._redo.pop()
        self._undo.append((label, copy.deepcopy(current)))
        return snapshot
