"""Modelo de dados do cronograma.

Este modelo é independente da biblioteca usada para ler os arquivos (MPXJ).
A interface trabalha apenas com estas classes, o que permite no futuro
criar/editar tarefas sem depender do formato de origem.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Iterator, Optional


class LinkType(str, Enum):
    FS = "TI"  # Término-Início (Finish-Start)
    SS = "II"  # Início-Início
    FF = "TT"  # Término-Término
    SF = "IT"  # Início-Término


@dataclass
class Dependency:
    predecessor_uid: int
    type: LinkType = LinkType.FS
    lag: str = ""  # texto já formatado, ex.: "+2 dias"
    lag_days: float = 0.0


@dataclass
class Task:
    uid: int
    id: Optional[int]
    name: str
    start: Optional[datetime] = None
    finish: Optional[datetime] = None
    duration: str = ""  # texto exibido, ex.: "5 dias"
    duration_days: Optional[float] = None  # duração em dias úteis (para edição)
    percent_complete: float = 0.0
    #: restrição "Não iniciar antes de" (SNET); definida ao digitar o início
    constraint_start: Optional[datetime] = None
    milestone: bool = False
    summary: bool = False
    critical: bool = False
    notes: str = ""
    resources: list[str] = field(default_factory=list)
    predecessors: list[Dependency] = field(default_factory=list)
    children: list["Task"] = field(default_factory=list)
    parent: Optional["Task"] = field(default=None, repr=False, compare=False)

    @property
    def outline_level(self) -> int:
        level, p = 1, self.parent
        while p is not None:
            level += 1
            p = p.parent
        return level

    @property
    def has_notes(self) -> bool:
        return bool(self.notes and self.notes.strip())

    def add_child(self, task: "Task") -> "Task":
        task.parent = self
        self.children.append(task)
        return task

    def walk(self) -> Iterator["Task"]:
        for child in self.children:
            yield child
            yield from child.walk()


@dataclass
class Project:
    title: str = ""
    file_path: str = ""
    author: str = ""
    start: Optional[datetime] = None
    finish: Optional[datetime] = None
    tasks: list[Task] = field(default_factory=list)  # tarefas de nível superior

    def add_task(self, task: Task) -> Task:
        task.parent = None
        self.tasks.append(task)
        return task

    def walk(self) -> Iterator[Task]:
        for t in self.tasks:
            yield t
            yield from t.walk()

    def task_by_uid(self, uid: int) -> Optional[Task]:
        return next((t for t in self.walk() if t.uid == uid), None)

    def date_range(self) -> tuple[Optional[datetime], Optional[datetime]]:
        starts = [t.start for t in self.walk() if t.start]
        finishes = [t.finish for t in self.walk() if t.finish]
        start = min(starts) if starts else self.start
        finish = max(finishes) if finishes else self.finish
        return start, finish
