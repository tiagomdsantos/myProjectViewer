"""Leitura de arquivos do MS Project (.mpp, .mpx, .xml) usando o MPXJ.

O MPXJ (https://www.mpxj.org) é uma biblioteca Java; o pacote ``mpxj`` do
PyPI a distribui junto com os jars e usa o JPype para chamá-la a partir do
Python. Por isso é necessário um Java Runtime (JRE 11+) disponível.

Ordem de busca do JVM:
  1. pasta ``jre/`` empacotada ao lado do executável (distribuição)
  2. variável de ambiente ``JAVA_HOME``
  3. detecção padrão do JPype (PATH, /usr/lib/jvm, registro do Windows...)
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..model import Dependency, LinkType, Project, Task

SUPPORTED_EXTENSIONS = (".mpp", ".mpx", ".xml", ".mpt")


class JavaNotFoundError(RuntimeError):
    pass


class ReadError(RuntimeError):
    pass


_jvm_ready = False


def _candidate_java_homes() -> list[Path]:
    homes: list[Path] = []
    # Distribuição (PyInstaller): jre/ dentro de _internal ou ao lado do executável.
    if getattr(sys, "_MEIPASS", None):
        homes.append(Path(sys._MEIPASS) / "jre")
    if getattr(sys, "frozen", False):
        homes.append(Path(sys.executable).resolve().parent / "jre")
    else:
        homes.append(Path(sys.argv[0]).resolve().parent / "jre")
    if os.environ.get("JAVA_HOME"):
        homes.append(Path(os.environ["JAVA_HOME"]))
    return homes


def _find_jvm_lib(java_home: Path) -> Optional[str]:
    names = ("libjvm.so", "libjvm.dylib", "jvm.dll")
    for sub in ("lib/server", "jre/lib/server", "bin/server", "lib", "jre/bin/server"):
        for name in names:
            p = java_home / sub / name
            if p.is_file():
                return str(p)
    return None


def ensure_jvm() -> None:
    """Inicia o JVM (uma única vez por processo) com os jars do MPXJ."""
    global _jvm_ready
    if _jvm_ready:
        return
    try:
        import jpype
        import mpxj  # noqa: F401  (adiciona os jars ao classpath)
    except ImportError as exc:  # pragma: no cover
        raise JavaNotFoundError(f"Dependência Python ausente: {exc}") from exc

    if not jpype.isJVMStarted():
        jvm_path = None
        for home in _candidate_java_homes():
            jvm_path = _find_jvm_lib(home)
            if jvm_path:
                break
        if jvm_path is None:
            try:
                jvm_path = jpype.getDefaultJVMPath()
            except Exception as exc:
                raise JavaNotFoundError(
                    "Nenhum Java Runtime encontrado. Instale um JRE 11 ou superior "
                    "(ex.: Eclipse Temurin) ou defina a variável JAVA_HOME."
                ) from exc
        jpype.startJVM(jvm_path, "-Djava.awt.headless=true", convertStrings=True)
    _jvm_ready = True


# --------------------------------------------------------------------------
# Conversões Java -> Python
# --------------------------------------------------------------------------

_UNITS = {
    "MINUTES": "min", "ELAPSED_MINUTES": "emin",
    "HOURS": "h", "ELAPSED_HOURS": "eh",
    "DAYS": "dias", "ELAPSED_DAYS": "edias",
    "WEEKS": "sem", "ELAPSED_WEEKS": "esem",
    "MONTHS": "meses", "ELAPSED_MONTHS": "emeses",
    "YEARS": "anos", "ELAPSED_YEARS": "eanos",
    "PERCENT": "%", "ELAPSED_PERCENT": "e%",
}

_LINK_TYPES = {
    "FINISH_START": LinkType.FS,
    "START_START": LinkType.SS,
    "FINISH_FINISH": LinkType.FF,
    "START_FINISH": LinkType.SF,
}


def _safe(obj: Any, method: str, default: Any = None) -> Any:
    try:
        value = getattr(obj, method)()
    except Exception:
        return default
    return default if value is None else value


def _to_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _format_duration(d: Any, signed: bool = False) -> str:
    if d is None:
        return ""
    try:
        amount = float(d.getDuration())
        unit = _UNITS.get(str(d.getUnits().name()), str(d.getUnits()))
    except Exception:
        return str(d)
    if amount == 1 and unit in ("dias", "meses", "anos"):
        unit = {"dias": "dia", "meses": "mês", "anos": "ano"}[unit]
    text = f"{amount:g} {unit}"
    if signed:
        if amount == 0:
            return ""
        text = ("+" if amount > 0 else "") + text
    return text


_DAYS_PER_UNIT = {
    "MINUTES": 1 / 480, "HOURS": 1 / 8, "DAYS": 1, "WEEKS": 5, "MONTHS": 20, "YEARS": 260,
}


def _duration_days(d: Any) -> Optional[float]:
    """Converte uma Duration do MPXJ em dias úteis (8 h/dia, 5 dias/semana)."""
    if d is None:
        return None
    try:
        unit = str(d.getUnits().name()).replace("ELAPSED_", "")
        return float(d.getDuration()) * _DAYS_PER_UNIT[unit]
    except Exception:
        return None


def _convert_task(jtask: Any) -> Task:
    task = Task(
        uid=int(_safe(jtask, "getUniqueID", 0)),
        id=_safe(jtask, "getID"),
        name=str(_safe(jtask, "getName", "")),
        start=_to_datetime(_safe(jtask, "getStart")),
        finish=_to_datetime(_safe(jtask, "getFinish")),
        duration=_format_duration(_safe(jtask, "getDuration")),
        duration_days=_duration_days(_safe(jtask, "getDuration")),
        percent_complete=float(_safe(jtask, "getPercentageComplete", 0) or 0),
        milestone=bool(_safe(jtask, "getMilestone", False)),
        summary=bool(_safe(jtask, "getSummary", False)),
        critical=bool(_safe(jtask, "getCritical", False)),
        notes=str(_safe(jtask, "getNotes", "")),
    )
    if task.id is not None:
        task.id = int(task.id)
    ctype = _safe(jtask, "getConstraintType")
    if ctype is not None and str(ctype.name()) in ("START_NO_EARLIER_THAN", "MUST_START_ON"):
        task.constraint_start = _to_datetime(_safe(jtask, "getConstraintDate"))

    for assignment in _safe(jtask, "getResourceAssignments", []) or []:
        resource = _safe(assignment, "getResource")
        name = _safe(resource, "getName") if resource is not None else None
        if name:
            task.resources.append(str(name))

    for rel in _safe(jtask, "getPredecessors", []) or []:
        pred = _safe(rel, "getPredecessorTask")
        if pred is None:
            continue
        rtype = _safe(rel, "getType")
        task.predecessors.append(
            Dependency(
                predecessor_uid=int(_safe(pred, "getUniqueID", 0)),
                type=_LINK_TYPES.get(str(rtype.name()) if rtype else "", LinkType.FS),
                lag=_format_duration(_safe(rel, "getLag"), signed=True),
                lag_days=_duration_days(_safe(rel, "getLag")) or 0.0,
            )
        )

    for jchild in _safe(jtask, "getChildTasks", []) or []:
        if _safe(jchild, "getNull", False):
            continue
        task.add_child(_convert_task(jchild))
    return task


def read_project(path: str | os.PathLike) -> Project:
    """Lê um arquivo de projeto e devolve um :class:`Project`."""
    path = Path(path)
    if not path.is_file():
        raise ReadError(f"Arquivo não encontrado: {path}")
    ensure_jvm()

    from org.mpxj.reader import UniversalProjectReader  # type: ignore

    try:
        jproject = UniversalProjectReader().read(str(path))
    except Exception as exc:
        raise ReadError(f"Não foi possível ler '{path.name}': {exc}") from exc
    if jproject is None:
        raise ReadError(f"Formato de arquivo não reconhecido: '{path.name}'")

    props = jproject.getProjectProperties()
    project = Project(
        title=str(_safe(props, "getProjectTitle", "") or path.stem),
        file_path=str(path),
        author=str(_safe(props, "getAuthor", "")),
        start=_to_datetime(_safe(props, "getStartDate")),
        finish=_to_datetime(_safe(props, "getFinishDate")),
    )

    roots = list(jproject.getChildTasks())
    # Arquivos .mpp normalmente têm uma "tarefa de resumo do projeto" (ID 0)
    # como raiz única; ela fica oculta, como no MS Project por padrão.
    if len(roots) == 1 and _safe(roots[0], "getID") == 0:
        roots = list(roots[0].getChildTasks())

    for jtask in roots:
        if _safe(jtask, "getNull", False):
            continue
        project.add_task(_convert_task(jtask))
    return project
