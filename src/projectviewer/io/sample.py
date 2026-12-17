"""Projeto de exemplo, útil para demonstrar a interface sem um arquivo .mpp."""
from __future__ import annotations

from datetime import datetime, timedelta

from ..editing import format_days
from ..model import Dependency, LinkType, Project, Task


def _d(day: int, hour: int = 8) -> datetime:
    return datetime(2026, 1, 5, hour) + timedelta(days=day)


def sample_project() -> Project:
    p = Project(title="Projeto de exemplo - Implantação de sistema", author="Exemplo")
    uid = iter(range(1, 1000))
    tid = iter(range(1, 1000))

    def task(name, start, days, pct=0, notes="", res=(), preds=(), crit=False):
        return Task(uid=next(uid), id=next(tid), name=name, start=_d(start),
                    finish=_d(start + days - 1, 17), duration=format_days(days), duration_days=days,
                    percent_complete=pct, notes=notes, resources=list(res),
                    predecessors=[Dependency(u, LinkType.FS) for u in preds],
                    critical=crit)

    def summary(name, children, notes=""):
        t = Task(uid=next(uid), id=next(tid), name=name, summary=True, notes=notes)
        for c in children:
            t.add_child(c)
        t.start = min(c.start for c in children)
        t.finish = max(c.finish for c in children)
        t.duration = f"{(t.finish.date() - t.start.date()).days + 1} dias"
        total = sum((c.finish - c.start).total_seconds() for c in children)
        t.percent_complete = round(sum(c.percent_complete * (c.finish - c.start).total_seconds()
                                       for c in children) / total) if total else 0
        return t

    # Os uids são atribuídos na ordem de criação: as folhas antes do resumo.
    planejamento = summary("Planejamento", [
        task("Levantamento de requisitos", 0, 5, 100, res=["Ana"], crit=True,
             notes="Entrevistas com as áreas de Financeiro, Compras e RH.\n"
                   "Ata das reuniões disponível na pasta compartilhada."),
        task("Análise de viabilidade", 5, 3, 100, res=["Bruno"], preds=[1], crit=True),
        task("Aprovação do escopo", 8, 1, 100, res=["Diretoria"], preds=[2], crit=True,
             notes="Aprovado pelo comitê em reunião extraordinária."),
    ], notes="Fase inicial do projeto.")
    marco1 = Task(uid=next(uid), id=next(tid), name="Escopo aprovado", start=_d(9),
                  finish=_d(9), duration="0 dias", duration_days=0, milestone=True, percent_complete=100,
                  predecessors=[Dependency(3, LinkType.FS)], critical=True)
    p.add_task(planejamento)
    p.add_task(marco1)

    dev = summary("Desenvolvimento", [
        summary("Back-end", [
            task("Modelagem do banco de dados", 10, 4, 80, res=["Carla"], preds=[5], crit=True),
            task("APIs de integração", 14, 8, 40, res=["Carla", "Diego"], preds=[6], crit=True,
                 notes="Integração com o ERP via REST.\nPendente: credenciais do ambiente "
                       "de homologação."),
        ]),
        summary("Front-end", [
            task("Protótipo de telas", 10, 5, 100, res=["Eva"], preds=[5]),
            task("Implementação das telas", 15, 9, 30, res=["Eva", "Fábio"], preds=[9]),
        ]),
    ])
    p.add_task(dev)
    p.add_task(Task(uid=next(uid), id=next(tid), name="Sistema pronto para testes",
                    start=_d(24), finish=_d(24), duration="0 dias", duration_days=0, milestone=True,
                    predecessors=[Dependency(7, LinkType.FS), Dependency(10, LinkType.FS)],
                    critical=True))
    marco_uid = p.tasks[-1].uid
    p.add_task(summary("Testes e implantação", [
        task("Testes integrados", 25, 6, 0, res=["Gabi"], preds=[marco_uid], crit=True,
             notes="Roteiro de testes no documento QA-001."),
        task("Treinamento dos usuários", 28, 3, 0, res=["Ana"], preds=[marco_uid]),
        task("Go-live", 31, 1, 0, res=["Equipe"], preds=[marco_uid + 1], crit=True),
    ]))
    # IDs de exibição seguem a ordem do esboço, como no MS Project.
    for n, t in enumerate(p.walk(), start=1):
        t.id = n
    return p
