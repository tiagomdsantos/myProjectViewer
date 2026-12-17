"""Operações de edição do cronograma, independentes da interface.

Regras seguem o comportamento do MS Project:
- *Indentar* (Tab): a tarefa vira subtarefa da tarefa imediatamente acima no
  mesmo nível, levando junto as próprias subtarefas.
- *Recuar* (Shift+Tab): a tarefa sobe um nível e passa a ficar logo após o
  antigo pai; as tarefas irmãs que vinham abaixo dela viram suas subtarefas.
- Tarefas com subtarefas viram *resumo*: datas, duração e % concluído são
  calculados a partir das subtarefas.
- *Vínculos* (TI, II, TT, IT, com defasagem) reagendam as sucessoras o mais
  cedo possível. Um início digitado vira a restrição "Não iniciar antes de".
  Vínculo em tarefa de resumo vale para todas as suas subtarefas.

Calendário simplificado: segunda a sexta, 08h–17h (8 h úteis por dia).
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, time, timedelta
from typing import Optional

from .model import Dependency, LinkType, Project, Task

DAY_START = time(8, 0)
DAY_END = time(17, 0)


# --------------------------------------------------------------- calendário
# O tempo útil é tratado como uma linha contínua de horas de trabalho:
# 8 h por dia (08–12 e 13–17), segunda a sexta. Isso torna simples somar
# durações e defasagens e converter de volta para data/hora.
_REF = date(2000, 1, 3)  # uma segunda-feira


def is_workday(d: date) -> bool:
    return d.weekday() < 5


def next_workday(d: date) -> date:
    while not is_workday(d):
        d += timedelta(days=1)
    return d


def to_work(dt: datetime) -> float:
    """Horas úteis desde a referência até ``dt``."""
    weeks, rem = divmod((dt.date() - _REF).days, 7)
    if rem >= 5:  # fim de semana = início da segunda seguinte
        return (weeks * 5 + 5) * 8.0
    h = dt.hour + dt.minute / 60
    if h <= 8:
        hours = 0.0
    elif h <= 12:
        hours = h - 8
    elif h <= 13:
        hours = 4.0
    elif h <= 17:
        hours = h - 9
    else:
        hours = 8.0
    return (weeks * 5 + rem) * 8.0 + hours


def from_work(w: float, finish: bool = False) -> datetime:
    """Inverso de :func:`to_work`. ``finish=True`` prefere o fim do dia
    anterior (17h) ao início do dia seguinte (08h), como num término."""
    w = round(w * 60) / 60
    idx, h = divmod(w, 8.0)
    idx = int(idx)
    if finish and h == 0:
        idx, h = idx - 1, 8.0
    weeks, r = divmod(idx, 5)
    d = _REF + timedelta(days=weeks * 7 + r)
    if h < 4 or (finish and h == 4):
        clock = 8 + h
    else:
        clock = 9 + h
    minutes = int(round(clock * 60))
    return datetime.combine(d, time(minutes // 60, minutes % 60))


def normalize_start(dt: datetime) -> datetime:
    """Leva o início para o começo de um dia útil."""
    return datetime.combine(next_workday(dt.date()), DAY_START)


def finish_for(start: datetime, days: float) -> datetime:
    """Término de uma tarefa que começa em ``start`` e dura ``days`` dias úteis."""
    if days <= 0:
        return start
    return from_work(to_work(start) + days * 8, finish=True)


def workdays_between(start: datetime, finish: datetime) -> float:
    """Dias úteis entre ``start`` e ``finish``."""
    return max(0.0, round((to_work(finish) - to_work(start)) / 8, 2))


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
    """Início digitado pelo usuário: vira restrição "Não iniciar antes de"."""
    task.start = normalize_start(start)
    task.constraint_start = task.start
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


# ------------------------------------------------------------------ vínculos
_TYPES = {"TI": LinkType.FS, "II": LinkType.SS, "TT": LinkType.FF, "IT": LinkType.SF,
          "FS": LinkType.FS, "SS": LinkType.SS, "FF": LinkType.FF, "SF": LinkType.SF}
_PRED_RE = re.compile(
    r"^\s*(\d+)\s*([A-Za-z]{2})?\s*(?:([+-])\s*(\d+(?:[.,]\d+)?\s*[A-Za-zçã]*))?\s*$")


def format_lag(days: float) -> str:
    if not days:
        return ""
    return ("+" if days > 0 else "-") + format_days(abs(days))


def format_predecessors(project: Project, task: Task) -> str:
    """Texto no estilo do MS Project: ``2;3II+1 dia``."""
    ids = {t.uid: t.id for t in project.walk()}
    parts = []
    for dep in task.predecessors:
        pid = ids.get(dep.predecessor_uid)
        if pid is None:
            continue
        text = str(pid)
        if dep.type != LinkType.FS or dep.lag_days:
            text += dep.type.value + format_lag(dep.lag_days)
        parts.append(text)
    return ";".join(parts)


def parse_predecessors(project: Project, task: Task, text: str) -> list[Dependency]:
    """Interpreta ``"2;3II+1d;5TT-2 dias"``. Levanta ``ValueError`` com a
    mensagem para o usuário se algo for inválido."""
    by_id = {t.id: t for t in project.walk()}
    deps: list[Dependency] = []
    seen: set[int] = set()
    for raw in re.split(r"[;,]", text or ""):
        if not raw.strip():
            continue
        m = _PRED_RE.match(raw)
        if not m:
            raise ValueError(f"Predecessora inválida: '{raw.strip()}'. "
                             "Use o formato 2, 2TI, 3II+1 dia ou 4TT-2d.")
        pid, kind, sign, lag_text = m.groups()
        pred = by_id.get(int(pid))
        if pred is None:
            raise ValueError(f"Não existe tarefa com ID {pid}.")
        if pred is task:
            raise ValueError("Uma tarefa não pode ser predecessora dela mesma.")
        if _is_relative(pred, task):
            raise ValueError(f"A tarefa {pid} é resumo ou subtarefa desta tarefa; "
                             "não é possível vinculá-las.")
        link = _TYPES.get((kind or "TI").upper())
        if link is None:
            raise ValueError(f"Tipo de vínculo desconhecido: '{kind}'. Use TI, II, TT ou IT.")
        lag = 0.0
        if sign:
            lag = parse_days(lag_text)
            if lag is None:
                raise ValueError(f"Defasagem inválida: '{lag_text}'.")
            lag = -lag if sign == "-" else lag
        if pred.uid in seen:
            continue
        seen.add(pred.uid)
        deps.append(Dependency(pred.uid, link, format_lag(lag), lag))
    old = task.predecessors
    task.predecessors = deps
    try:
        if has_cycle(project):
            raise ValueError("Esses vínculos criariam uma referência circular.")
    finally:
        task.predecessors = old
    return deps


def _ancestors(task: Task) -> list[Task]:
    out, p = [], task.parent
    while p is not None:
        out.append(p)
        p = p.parent
    return out


def _is_relative(a: Task, b: Task) -> bool:
    return a in _ancestors(b) or b in _ancestors(a)


def _leaves(task: Task) -> list[Task]:
    return [task] if not task.children else [t for t in task.walk() if not t.children]


def _effective_preds(task: Task) -> list[Dependency]:
    """Vínculos da tarefa e os herdados de seus resumos."""
    deps = list(task.predecessors)
    for a in _ancestors(task):
        deps.extend(a.predecessors)
    return deps


def _leaf_graph(project: Project) -> tuple[dict[int, Task], dict[int, set[int]]]:
    by_uid = {t.uid: t for t in project.walk()}
    graph: dict[int, set[int]] = {}
    for leaf in (t for t in by_uid.values() if not t.children):
        deps = set()
        for dep in _effective_preds(leaf):
            pred = by_uid.get(dep.predecessor_uid)
            if pred is not None:
                deps.update(p.uid for p in _leaves(pred))
        deps.discard(leaf.uid)
        graph[leaf.uid] = deps
    return by_uid, graph


def has_cycle(project: Project) -> bool:
    _, graph = _leaf_graph(project)
    state: dict[int, int] = {}  # 1 = visitando, 2 = concluído

    def visit(n: int) -> bool:
        state[n] = 1
        for m in graph.get(n, ()):
            if state.get(m) == 1 or (m not in state and visit(m)):
                return True
        state[n] = 2
        return False

    return any(n not in state and visit(n) for n in graph)


def link_tasks(project: Project, tasks: list[Task]) -> int:
    """Vincula as tarefas em sequência (TI). Devolve quantos vínculos criou."""
    created = 0
    for a, b in zip(tasks, tasks[1:]):
        if a is b or _is_relative(a, b) or any(d.predecessor_uid == a.uid for d in b.predecessors):
            continue
        b.predecessors.append(Dependency(a.uid))
        if has_cycle(project):
            b.predecessors.pop()
            continue
        created += 1
    if created:
        reschedule(project, tasks)
    return created


def unlink_tasks(project: Project, tasks: list[Task]) -> int:
    """Remove vínculos entre as tarefas; com uma só, remove todos os dela."""
    uids = {t.uid for t in tasks}
    removed = 0
    for t in project.walk():
        keep = []
        for d in t.predecessors:
            if len(tasks) == 1:
                drop = t.uid in uids or d.predecessor_uid in uids
            else:
                drop = t.uid in uids and d.predecessor_uid in uids
            if drop:
                removed += 1
            else:
                keep.append(d)
        t.predecessors = keep
    if removed:
        reschedule(project, tasks)
    return removed


def _span(task: Task) -> tuple[Optional[datetime], Optional[datetime]]:
    if not task.children:
        return task.start, task.finish or task.start
    leaves = [t for t in _leaves(task) if t.start]
    if not leaves:
        return None, None
    return min(t.start for t in leaves), max(t.finish or t.start for t in leaves)


def reschedule(project: Project, seeds: Optional[list[Task]] = None) -> None:
    """Reagenda o mais cedo possível as tarefas afetadas pelos vínculos.

    Com ``seeds``, recalcula só essas tarefas e tudo que depende delas (as
    datas lidas do arquivo, fora dessa cadeia, ficam intactas). Sem ``seeds``,
    recalcula todas as tarefas que têm predecessoras.
    """
    by_uid, graph = _leaf_graph(project)
    succs: dict[int, set[int]] = {n: set() for n in graph}
    for n, deps in graph.items():
        for d in deps:
            succs.setdefault(d, set()).add(n)

    if seeds is None:
        affected = set(graph)
    else:
        affected, stack = set(), [l.uid for s in seeds for l in _leaves(s) if l.uid in graph]
        while stack:
            n = stack.pop()
            if n not in affected:
                affected.add(n)
                stack.extend(succs.get(n, ()))

    # ordem topológica (Kahn) restrita às tarefas afetadas
    indeg = {n: len(graph[n] & affected) for n in affected}
    queue = sorted(n for n, k in indeg.items() if k == 0)
    order = []
    while queue:
        n = queue.pop(0)
        order.append(n)
        for m in succs.get(n, ()):
            if m in indeg:
                indeg[m] -= 1
                if indeg[m] == 0:
                    queue.append(m)

    for uid in order:
        task = by_uid[uid]
        if task.start is None:
            continue
        days = task.duration_days
        if days is None:
            days = workdays_between(task.start, task.finish) if task.finish else 0.0
        bound = to_work(task.constraint_start) if task.constraint_start else None
        eff = _effective_preds(task)
        for dep in eff:
            pred = by_uid.get(dep.predecessor_uid)
            if pred is None:
                continue
            ps, pf = _span(pred)
            if ps is None:
                continue
            lag = dep.lag_days * 8
            if dep.type == LinkType.FS:
                b = to_work(pf) + lag
            elif dep.type == LinkType.SS:
                b = to_work(ps) + lag
            elif dep.type == LinkType.FF:
                b = to_work(pf) + lag - days * 8
            else:  # SF
                b = to_work(ps) + lag - days * 8
            bound = b if bound is None else max(bound, b)
        if bound is None:
            continue
        if not eff and to_work(task.start) >= bound:
            continue  # sem vínculos e respeitando a restrição: fica onde está
        start = from_work(bound)
        task.start = start
        task.finish = finish_for(start, days)
    refresh(project)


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
