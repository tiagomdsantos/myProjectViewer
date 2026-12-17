"""Gráfico de Gantt sincronizado com a QTreeView de tarefas.

O Gantt não mantém lista própria de linhas: a cada pintura ele pergunta à
árvore quais linhas estão visíveis e em que posição (``visualRect``). Assim,
rolagem vertical, expandir/recolher e seleção ficam sempre alinhados.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from PySide6.QtCore import QModelIndex, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFontMetrics, QMouseEvent, QPainter, QPainterPath,
                           QPalette, QPen, QPolygonF, QWheelEvent)
from PySide6.QtWidgets import QAbstractScrollArea, QToolTip, QTreeView

from ..model import LinkType, Task
from .task_model import TaskRole

MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
WEEKDAYS = "STQQSSD"  # segunda..domingo

MIN_PPD, MAX_PPD = 0.5, 120.0  # pixels por dia

BAR = QColor("#5b8def")
BAR_PROGRESS = QColor("#2a56a8")
CRIT = QColor("#e57373")
CRIT_PROGRESS = QColor("#a8322d")
SUMMARY = QColor("#3c3c3c")
MILESTONE = QColor("#222222")
LINK = QColor("#4a6fa5")
TODAY = QColor("#d32f2f")
SELECTION = QColor(51, 120, 220, 45)
WEEKEND = QColor(0, 0, 0, 14)


def _day_fraction(dt: datetime) -> float:
    """Converte hora do dia em fração do dia, tratando 08h–17h como o dia útil."""
    hours = dt.hour + dt.minute / 60
    return min(max((hours - 8) / 9, 0.0), 1.0)


class GanttView(QAbstractScrollArea):
    taskClicked = Signal(QModelIndex)
    zoomChanged = Signal(float)

    def __init__(self, tree: QTreeView, parent=None):
        super().__init__(parent)
        self._tree = tree
        self._ppd = 24.0
        self._origin = date.today()
        self._end = date.today() + timedelta(days=60)
        self.show_links = True
        self.show_today = True

        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setFrameShape(tree.frameShape())
        self.viewport().setMouseTracking(True)
        self.viewport().setBackgroundRole(QPalette.Base)
        self.viewport().setAutoFillBackground(True)

        tree.verticalScrollBar().valueChanged.connect(self.viewport().update)
        tree.expanded.connect(self.viewport().update)
        tree.collapsed.connect(self.viewport().update)
        self.horizontalScrollBar().valueChanged.connect(self.viewport().update)

    # ------------------------------------------------------------------ API
    def reset_range(self) -> None:
        model = self._tree.model()
        start, finish = (model.project().date_range() if model is not None else (None, None))
        start = (start or datetime.now()).date()
        finish = (finish or datetime.now()).date()
        today = date.today()
        # o intervalo inclui hoje, para que "Ir para hoje" sempre funcione
        start, finish = min(start, today), max(finish, today)
        self._origin = start - timedelta(days=start.weekday() + 7)  # segunda anterior
        self._end = finish + timedelta(days=21)
        self._update_scrollbar()
        self.horizontalScrollBar().setValue(int(7 * self._ppd))
        self.viewport().update()

    def update_range(self) -> None:
        """Recalcula o intervalo após edições, sem mudar o que está na tela."""
        old_origin, value = self._origin, self.horizontalScrollBar().value()
        model = self._tree.model()
        start, finish = model.project().date_range() if model is not None else (None, None)
        today = date.today()
        start = min((start or datetime.now()).date(), today)
        finish = max((finish or datetime.now()).date(), today)
        self._origin = min(self._origin, start - timedelta(days=start.weekday() + 7))
        self._end = max(self._end, finish + timedelta(days=21))
        self._update_scrollbar()
        self.horizontalScrollBar().setValue(int(value + (old_origin - self._origin).days * self._ppd))
        self.viewport().update()

    def zoom(self) -> float:
        return self._ppd

    def set_zoom(self, ppd: float, anchor_x: Optional[float] = None) -> None:
        ppd = min(max(ppd, MIN_PPD), MAX_PPD)
        if anchor_x is None:
            anchor_x = self.viewport().width() / 2
        day_at_anchor = (self.horizontalScrollBar().value() + anchor_x) / self._ppd
        self._ppd = ppd
        self._update_scrollbar()
        self.horizontalScrollBar().setValue(int(day_at_anchor * ppd - anchor_x))
        self.viewport().update()
        self.zoomChanged.emit(ppd)

    def zoom_in(self) -> None:
        self.set_zoom(self._ppd * 1.25)

    def zoom_out(self) -> None:
        self.set_zoom(self._ppd / 1.25)

    def scroll_to_date(self, d: date) -> None:
        x = (d - self._origin).days * self._ppd
        self.horizontalScrollBar().setValue(int(x - self.viewport().width() / 3))

    def scroll_to_task(self, task: Task, force: bool = False) -> None:
        """Garante que a barra da tarefa esteja visível.

        Se a barra já aparece (mesmo que parcialmente) nada muda, para não
        "pular" a tela a cada clique; ``force`` sempre reposiciona.
        """
        span = self._bar_span(task)
        if span is None:
            return
        bar = self.horizontalScrollBar()
        view_w = self.viewport().width()
        margin = 40
        x1, x2 = span[0] + bar.value(), span[1] + bar.value()  # coordenadas absolutas
        visible = x2 >= bar.value() + margin / 2 and x1 <= bar.value() + view_w - margin
        if visible and not force:
            return
        if x2 - x1 + 2 * margin <= view_w:
            bar.setValue(int((x1 + x2) / 2 - view_w / 2))  # centraliza a barra
        else:
            bar.setValue(int(x1 - margin))  # barra longa: mostra o início

    # --------------------------------------------------------- coordenadas
    def _header_h(self) -> int:
        return self._tree.header().height()

    def _x(self, dt: datetime | date) -> float:
        if isinstance(dt, datetime):
            days = (dt.date() - self._origin).days + _day_fraction(dt)
        else:
            days = (dt - self._origin).days
        return days * self._ppd - self.horizontalScrollBar().value()

    def _bar_span(self, task: Task) -> Optional[tuple[float, float]]:
        if task.start is None:
            return None
        finish = task.finish or task.start
        x1, x2 = self._x(task.start), self._x(finish)
        return x1, max(x2, x1)

    def _row_rect(self, index: QModelIndex) -> Optional[QRectF]:
        r = self._tree.visualRect(index)
        if not r.isValid():
            return None
        return QRectF(0, r.top() + self._header_h(), self.viewport().width(), r.height())

    def _visible_indexes(self) -> list[QModelIndex]:
        out = []
        idx = self._tree.indexAt(QPoint(1, 1))
        limit = self._tree.viewport().height()
        while idx.isValid():
            r = self._tree.visualRect(idx)
            if r.top() > limit:
                break
            out.append(idx.siblingAtColumn(0))
            idx = self._tree.indexBelow(idx)
        return out

    def _update_scrollbar(self) -> None:
        total = int((self._end - self._origin).days * self._ppd)
        bar = self.horizontalScrollBar()
        bar.setRange(0, max(0, total - self.viewport().width()))
        bar.setPageStep(self.viewport().width())
        bar.setSingleStep(max(1, int(self._ppd)))

    # ------------------------------------------------------------- eventos
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_scrollbar()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.set_zoom(self._ppd * factor, event.position().x())
        elif event.modifiers() & Qt.ShiftModifier or event.angleDelta().x():
            delta = event.angleDelta().x() or event.angleDelta().y()
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta)
        else:
            vbar = self._tree.verticalScrollBar()
            steps = -event.angleDelta().y() / 120 * 3
            vbar.setValue(vbar.value() + int(steps * max(1, vbar.singleStep())))
        event.accept()

    def _index_at(self, pos: QPoint) -> QModelIndex:
        y = pos.y() - self._header_h()
        if y < 0:
            return QModelIndex()
        return self._tree.indexAt(QPoint(1, y))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        idx = self._index_at(event.position().toPoint())
        if idx.isValid():
            self.taskClicked.emit(idx)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        idx = self._index_at(pos)
        task: Optional[Task] = idx.data(TaskRole) if idx.isValid() else None
        span = self._bar_span(task) if task else None
        if task and span and span[0] - 6 <= pos.x() <= span[1] + 6:
            fmt = "%d/%m/%Y %H:%M"
            lines = [f"<b>{task.name}</b>"]
            if task.start:
                lines.append(f"Início: {task.start.strftime(fmt)}")
            if task.finish:
                lines.append(f"Término: {task.finish.strftime(fmt)}")
            if task.duration:
                lines.append(f"Duração: {task.duration}")
            lines.append(f"Concluído: {task.percent_complete:.0f}%")
            if task.resources:
                lines.append("Recursos: " + ", ".join(task.resources))
            QToolTip.showText(event.globalPosition().toPoint(), "<br>".join(lines), self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    # ------------------------------------------------------------- pintura
    def paintEvent(self, event) -> None:
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.viewport().width(), self.viewport().height()
        hh = self._header_h()

        self._paint_grid(p, hh, w, h)
        indexes = self._visible_indexes()
        self._paint_selection(p, indexes)

        positions: dict[int, tuple[QRectF, Task]] = {}
        for idx in indexes:
            task: Task = idx.data(TaskRole)
            rect = self._row_rect(idx)
            if task is None or rect is None:
                continue
            positions[task.uid] = (rect, task)

        if self.show_links:
            self._paint_links(p, indexes, positions)
        for rect, task in positions.values():
            self._paint_task(p, rect, task)

        if self.show_today:
            x = self._x(datetime.now())
            if 0 <= x <= w:
                p.setPen(QPen(TODAY, 1.5, Qt.DashLine))
                p.drawLine(QPointF(x, hh), QPointF(x, h))

        self._paint_header(p, hh, w)
        p.end()

    def _paint_grid(self, p: QPainter, hh: int, w: int, h: int) -> None:
        if self._ppd < 6:
            return
        scroll = self.horizontalScrollBar().value()
        first = int(scroll // self._ppd)
        last = int((scroll + w) // self._ppd) + 1
        grid_pen = QPen(self.palette().color(QPalette.Mid))
        grid_pen.setWidthF(0.5)
        for n in range(first, last + 1):
            d = self._origin + timedelta(days=n)
            x = n * self._ppd - scroll
            if d.weekday() >= 5:
                p.fillRect(QRectF(x, hh, self._ppd, h - hh), WEEKEND)
            if d.weekday() == 0:
                p.setPen(grid_pen)
                p.drawLine(QPointF(x, hh), QPointF(x, h))

    def _paint_selection(self, p: QPainter, indexes: list[QModelIndex]) -> None:
        sel = self._tree.selectionModel()
        if sel is None:
            return
        for idx in indexes:
            if sel.isRowSelected(idx.row(), idx.parent()):
                rect = self._row_rect(idx)
                if rect is not None:
                    p.fillRect(rect, SELECTION)

    def _paint_task(self, p: QPainter, rect: QRectF, task: Task) -> None:
        span = self._bar_span(task)
        if span is None:
            return
        x1, x2 = span
        cy = rect.center().y()
        bar_h = max(6.0, rect.height() * 0.5)
        text_color = self.palette().color(QPalette.Text)
        fm = QFontMetrics(p.font())
        label = ""

        if task.milestone:
            s = bar_h * 0.75
            diamond = QPolygonF([QPointF(x2, cy - s), QPointF(x2 + s, cy),
                                 QPointF(x2, cy + s), QPointF(x2 - s, cy)])
            p.setPen(Qt.NoPen)
            p.setBrush(CRIT_PROGRESS if task.critical else MILESTONE)
            p.drawPolygon(diamond)
            label = task.finish.strftime("%d/%m") if task.finish else ""
            label_x = x2 + s + 4
        elif task.summary:
            top = cy - bar_h / 2
            thick = bar_h * 0.45
            p.setPen(Qt.NoPen)
            p.setBrush(SUMMARY)
            p.drawRect(QRectF(x1, top, max(x2 - x1, 1), thick))
            tri = bar_h * 0.55
            for x in (x1, x2):
                p.drawPolygon(QPolygonF([QPointF(x - tri / 2, top), QPointF(x + tri / 2, top),
                                         QPointF(x, top + thick + tri * 0.8)]))
            label_x = x2 + tri
        else:
            bar = QRectF(x1, cy - bar_h / 2, max(x2 - x1, 2), bar_h)
            base, prog = (CRIT, CRIT_PROGRESS) if task.critical else (BAR, BAR_PROGRESS)
            p.setPen(QPen(prog.darker(115), 0.8))
            p.setBrush(base)
            p.drawRoundedRect(bar, 2, 2)
            if task.percent_complete > 0:
                pr = QRectF(bar)
                pr.setWidth(bar.width() * min(task.percent_complete, 100) / 100)
                pr.adjust(0, bar_h * 0.3, 0, -bar_h * 0.3)
                p.setPen(Qt.NoPen)
                p.setBrush(prog)
                p.drawRect(pr)
            label = ", ".join(task.resources)
            label_x = bar.right() + 5

        if label:
            p.setPen(text_color)
            p.drawText(QPointF(label_x, cy + fm.ascent() / 2 - 1), label)

    def _paint_links(self, p: QPainter, indexes: list[QModelIndex],
                     positions: dict[int, tuple[QRectF, Task]]) -> None:
        model = self._tree.model()
        if model is None:
            return
        project = model.project()
        pen = QPen(LINK, 1.0)
        p.setPen(pen)
        visible_uids = set(positions)

        def locate(uid: int) -> Optional[tuple[QRectF, Task]]:
            if uid in positions:
                return positions[uid]
            task = project.task_by_uid(uid)
            if task is None:
                return None
            rect = self._row_rect(model.index_for_task(task))
            return (rect, task) if rect is not None else None

        # sucessoras visíveis e sucessoras de predecessoras visíveis
        succ_tasks = [t for _, t in positions.values()]
        for t in project.walk():
            if t.uid not in visible_uids and any(d.predecessor_uid in visible_uids
                                                 for d in t.predecessors):
                succ_tasks.append(t)

        for succ in succ_tasks:
            for dep in succ.predecessors:
                src = locate(dep.predecessor_uid)
                dst = positions.get(succ.uid) or locate(succ.uid)
                if src is None or dst is None:
                    continue
                self._draw_link(p, src, dst, dep.type)

    def _draw_link(self, p: QPainter, src: tuple[QRectF, Task], dst: tuple[QRectF, Task],
                   kind: LinkType) -> None:
        (r1, t1), (r2, t2) = src, dst
        s1, s2 = self._bar_span(t1), self._bar_span(t2)
        if s1 is None or s2 is None:
            return
        from_finish = kind in (LinkType.FS, LinkType.FF)
        to_start = kind in (LinkType.FS, LinkType.SS)
        x1 = s1[1] if from_finish else s1[0]
        x2 = s2[0] if to_start else s2[1]
        if t1.milestone:
            x1 = s1[1]
        y1, y2 = r1.center().y(), r2.center().y()
        gap = 7.0
        path = QPainterPath(QPointF(x1, y1))
        out_x = x1 + gap if from_finish else x1 - gap
        path.lineTo(out_x, y1)
        if (to_start and x2 - gap >= out_x) or (not to_start and x2 + gap <= out_x):
            # caminho direto: desce/sobe até a linha da sucessora
            path.lineTo(out_x, y2)
        else:
            # contorno: passa entre as linhas e volta
            mid = (r2.top() if y2 > y1 else r2.bottom())
            path.lineTo(out_x, mid)
            in_x = x2 - gap if to_start else x2 + gap
            path.lineTo(in_x, mid)
            path.lineTo(in_x, y2)
        path.lineTo(x2, y2)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        a = 4.0
        head = (QPolygonF([QPointF(x2, y2), QPointF(x2 - a, y2 - a), QPointF(x2 - a, y2 + a)])
                if to_start else
                QPolygonF([QPointF(x2, y2), QPointF(x2 + a, y2 - a), QPointF(x2 + a, y2 + a)]))
        p.setBrush(LINK)
        p.drawPolygon(head)

    def _paint_header(self, p: QPainter, hh: int, w: int) -> None:
        pal = self.palette()
        p.fillRect(QRectF(0, 0, w, hh), pal.color(QPalette.Button))
        p.setPen(QPen(pal.color(QPalette.Mid)))
        p.drawLine(QPointF(0, hh - 0.5), QPointF(w, hh - 0.5))
        mid = hh / 2
        p.drawLine(QPointF(0, mid), QPointF(w, mid))
        scroll = self.horizontalScrollBar().value()
        first = self._origin + timedelta(days=int(scroll // self._ppd) - 1)
        last = self._origin + timedelta(days=int((scroll + w) // self._ppd) + 1)
        ppd = self._ppd

        if ppd >= 14:
            top = self._ticks(first, last, "week")
            bottom = self._ticks(first, last, "day")
            top_fmt = lambda d: f"{d.day:02d} {MONTHS[d.month - 1]} {d.year}"
            bottom_fmt = (lambda d: f"{WEEKDAYS[d.weekday()]} {d.day}") if ppd >= 34 else \
                (lambda d: WEEKDAYS[d.weekday()])
        elif ppd >= 3:
            top = self._ticks(first, last, "month")
            bottom = self._ticks(first, last, "week")
            top_fmt = lambda d: f"{MONTHS[d.month - 1]} {d.year}"
            bottom_fmt = lambda d: f"{d.day:02d}"
        else:
            top = self._ticks(first, last, "year")
            bottom = self._ticks(first, last, "month")
            top_fmt = lambda d: str(d.year)
            bottom_fmt = (lambda d: MONTHS[d.month - 1]) if ppd >= 1.2 else \
                (lambda d: MONTHS[d.month - 1][0].upper())

        text_pen = QPen(pal.color(QPalette.ButtonText))
        line_pen = QPen(pal.color(QPalette.Mid))
        for row_top, row_h, ticks, fmt in ((0, mid, top, top_fmt), (mid, hh - mid, bottom, bottom_fmt)):
            for a, b in zip(ticks, ticks[1:]):
                xa, xb = self._x(a), self._x(b)
                p.setPen(line_pen)
                p.drawLine(QPointF(xa, row_top), QPointF(xa, row_top + row_h))
                p.setPen(text_pen)
                cell = QRectF(xa + 3, row_top, xb - xa - 4, row_h)
                left = Qt.AlignLeft if ticks is top else Qt.AlignHCenter
                p.drawText(cell, left | Qt.AlignVCenter, fmt(a))

    @staticmethod
    def _ticks(first: date, last: date, unit: str) -> list[date]:
        if unit == "day":
            d = first
        elif unit == "week":
            d = first - timedelta(days=first.weekday())
        elif unit == "month":
            d = first.replace(day=1)
        else:
            d = first.replace(month=1, day=1)
        out = []
        while True:
            out.append(d)
            if d > last:
                break
            if unit == "day":
                d += timedelta(days=1)
            elif unit == "week":
                d += timedelta(days=7)
            elif unit == "month":
                d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
            else:
                d = date(d.year + 1, 1, 1)
        return out
