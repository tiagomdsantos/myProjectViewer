"""Gravação do projeto em MSPDI XML (formato XML do MS Project) via MPXJ.

O MPXJ não grava .mpp (nenhuma biblioteca aberta grava). O XML gerado aqui
é aberto normalmente pelo MS Project (Arquivo > Abrir > XML) e pode ser salvo
como .mpp por lá.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from ..model import LinkType, Project, Task
from .mpxj_reader import ensure_jvm

_RELATION = {
    LinkType.FS: "FINISH_START",
    LinkType.SS: "START_START",
    LinkType.FF: "FINISH_FINISH",
    LinkType.SF: "START_FINISH",
}


def _ldt(dt: datetime | None) -> Any:
    if dt is None:
        return None
    from java.time import LocalDateTime  # type: ignore
    return LocalDateTime.of(dt.year, dt.month, dt.day, dt.hour, dt.minute)


def _linked(task: Task) -> bool:
    """Tem predecessoras próprias ou herdadas de algum resumo?"""
    node = task
    while node is not None:
        if node.predecessors:
            return True
        node = node.parent
    return False


def write_mspdi(project: Project, path: str | os.PathLike) -> None:
    ensure_jvm()
    from java.lang import Integer  # type: ignore
    from org.mpxj import (ConstraintType, Duration, ProjectFile, Relation,  # type: ignore
                          RelationType, TimeUnit)
    from org.mpxj.mspdi import MSPDIWriter  # type: ignore

    pf = ProjectFile()
    calendar = pf.addDefaultBaseCalendar()
    pf.setDefaultCalendar(calendar)
    props = pf.getProjectProperties()
    props.setProjectTitle(project.title or Path(path).stem)
    if project.author:
        props.setAuthor(project.author)
    start, _ = project.date_range()
    if start:
        props.setStartDate(_ldt(start))

    resources: dict[str, Any] = {}
    jtasks: dict[int, Any] = {}

    def add(task: Task, jparent: Any) -> None:
        jt = jparent.addTask() if jparent is not None else pf.addTask()
        jt.setUniqueID(Integer(task.uid))
        if task.id is not None:
            jt.setID(Integer(task.id))
        jt.setName(task.name)
        jt.setStart(_ldt(task.start))
        jt.setFinish(_ldt(task.finish))
        if task.duration_days is not None:
            jt.setDuration(Duration.getInstance(float(task.duration_days), TimeUnit.DAYS))
        jt.setPercentageComplete(float(task.percent_complete))
        jt.setMilestone(task.milestone)
        jt.setSummary(bool(task.children))
        if task.notes:
            jt.setNotes(task.notes)
        snet = task.constraint_start
        if snet is None and not task.children and task.start and not _linked(task):
            # Sem vínculos nem restrição o MS Project levaria a tarefa para o
            # início do projeto; a restrição mantém a data que ela tem aqui.
            snet = task.start
        if snet is not None and not task.children:
            jt.setConstraintType(ConstraintType.START_NO_EARLIER_THAN)
            jt.setConstraintDate(_ldt(snet))
        for name in task.resources:
            if name not in resources:
                r = pf.addResource()
                r.setName(name)
                resources[name] = r
            jt.addResourceAssignment(resources[name])
        jtasks[task.uid] = jt
        for child in task.children:
            add(child, jt)

    for t in project.tasks:
        add(t, None)

    for task in project.walk():
        for dep in task.predecessors:
            pred = jtasks.get(dep.predecessor_uid)
            if pred is None:
                continue
            builder = (Relation.Builder().predecessorTask(pred)
                       .type(getattr(RelationType, _RELATION[dep.type]))
                       .lag(Duration.getInstance(float(dep.lag_days), TimeUnit.DAYS)))
            jtasks[task.uid].addPredecessor(builder)

    MSPDIWriter().write(pf, str(path))
