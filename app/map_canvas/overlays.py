import math
import time
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF, QUndoCommand,
)
from core.config import UNITS_PER_FT
from core.math_utils import Snap, fmt_distance, fmt_len, measure_distance_ft

# ----------------------------------------------------------------------------- pointer, ruler, AoE & whiteboard
class Pointer:
    laser = False
    dm = None
    tv = None


class Ruler:
    active = False
    start = None
    end = None


class Template:
    shape = "Circle"
    size_ft = 20
    color = QColor("#ef4444")
    active = False
    start = None
    end = None


class Chalk:
    mode = "Pen"
    color = QColor("#ef4444")
    width = 4
    strokes = []
    cur = None


class Ping:
    """Short-lived animated ripple pings synced across DM and Player screens."""
    DURATION = 1.9
    active = []  # list of dicts: {pos: QPointF, color: QColor, label: str, t0: float}


def add_ping(pt, color="#38bdf8", label=""):
    now = time.monotonic()
    Ping.active[:] = [pg for pg in Ping.active if (now - pg["t0"]) < Ping.DURATION]
    Ping.active.append({
        "pos": QPointF(pt),
        "color": QColor(color),
        "label": str(label or ""),
        "t0": now,
    })


def has_active_pings() -> bool:
    if not Ping.active:
        return False
    now = time.monotonic()
    Ping.active[:] = [pg for pg in Ping.active if (now - pg["t0"]) < Ping.DURATION]
    return bool(Ping.active)


def draw_pings(view, p):
    if not Ping.active:
        return
    now = time.monotonic()
    Ping.active[:] = [pg for pg in Ping.active if (now - pg["t0"]) < Ping.DURATION]
    if not Ping.active:
        return
    z = view.transform().m11()
    if z <= 0:
        return
    p.setRenderHint(QPainter.Antialiasing)
    for pg in Ping.active:
        age = (now - pg["t0"]) / Ping.DURATION
        fade = max(0.0, 1.0 - age)
        col = QColor(pg["color"])
        p.save()
        p.translate(pg["pos"])
        p.scale(1.0 / z, 1.0 / z)

        # Two expanding concentric rings + glowing core dot
        for ring_i, delay in enumerate((0.0, 0.25)):
            t = max(0.0, min(1.0, (age - delay) / max(0.01, 1.0 - delay)))
            if age >= delay:
                rad = 10.0 + t * 52.0
                ring_col = QColor(col)
                ring_col.setAlpha(int(225 * (1.0 - t) * (1.0 - t)))
                p.setPen(QPen(ring_col, 3.0 if ring_i == 0 else 2.0))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(0, 0), rad, rad)

        dot_col = QColor(col)
        dot_col.setAlpha(int(240 * fade))
        p.setPen(QPen(QColor(255, 255, 255, int(235 * fade)), 2.0))
        p.setBrush(dot_col)
        p.drawEllipse(QPointF(0, 0), 6.5, 6.5)

        if pg["label"]:
            font = QFont()
            font.setBold(True)
            font.setPixelSize(11)
            p.setFont(font)
            fm = QFontMetricsF(font)
            tw = fm.horizontalAdvance(pg["label"]) + 12
            box = QRectF(-tw / 2, -32, tw, 18)
            bg = QColor(15, 23, 42, int(215 * fade))
            bd = QColor(col)
            bd.setAlpha(int(210 * fade))
            p.setBrush(bg)
            p.setPen(QPen(bd, 1.2))
            p.drawRoundedRect(box, 5, 5)
            p.setPen(QColor(248, 250, 252, int(245 * fade)))
            p.drawText(box, Qt.AlignCenter, pg["label"])
        p.restore()


def seg_dist(p, a, b):
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length2 = dx * dx + dy * dy
    t = 0 if length2 == 0 else max(0, min(1, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / length2))
    return math.hypot(p.x() - (a.x() + t * dx), p.y() - (a.y() + t * dy))


def stroke_near(st, pt, r):
    pts = st["pts"]
    if st["mode"] == "Circle":
        rect = QRectF(pts[0], pts[1]).normalized()
        c = rect.center()
        a, b = max(rect.width() / 2, 1e-6), max(rect.height() / 2, 1e-6)
        d = math.hypot((pt.x() - c.x()) / a, (pt.y() - c.y()) / b)
        return abs(d - 1) * min(a, b) <= r
    if len(pts) == 1:
        return math.hypot(pt.x() - pts[0].x(), pt.y() - pts[0].y()) <= r
    return any(seg_dist(pt, pts[i], pts[i + 1]) <= r for i in range(len(pts) - 1))


def chalk_begin(pt, z, pressure=None):
    if Chalk.mode == "Erase":
        chalk_move(pt, z)
        return
    two = Chalk.mode in ("Circle", "Arrow")
    Chalk.cur = {
        "mode": Chalk.mode,
        "color": QColor(Chalk.color),
        "width": Chalk.width,
        "pts": [QPointF(pt), QPointF(pt)] if two else [QPointF(pt)],
    }
    if pressure is not None and not two:
        Chalk.cur["pressures"] = [float(pressure)]
    Chalk.strokes.append(Chalk.cur)


def chalk_move(pt, z, pressure=None):
    if Chalk.mode == "Erase":
        r = 14 / z
        Chalk.strokes[:] = [st for st in Chalk.strokes if not stroke_near(st, pt, r)]
        return
    cur = Chalk.cur
    if cur is None:
        return
    if cur["mode"] in ("Circle", "Arrow"):
        cur["pts"][1] = QPointF(pt)
    elif (pt - cur["pts"][-1]).manhattanLength() * z >= 2:
        cur["pts"].append(QPointF(pt))
        if pressure is not None:
            prs = cur.get("pressures")
            if prs is None:
                prs = [1.0] * max(0, len(cur["pts"]) - 1)
                cur["pressures"] = prs
            prs.append(float(pressure))
        elif "pressures" in cur:
            prs = cur["pressures"]
            prs.append(prs[-1] if prs else 1.0)


def chalk_end():
    Chalk.cur = None


def draw_chalk(view, p):
    if not Chalk.strokes:
        return
    z = view.transform().m11()
    p.setRenderHint(QPainter.Antialiasing)
    for st in Chalk.strokes:
        col, w = QColor(st["color"]), st["width"]
        if st["mode"] == "Highlighter":
            col.setAlpha(110)
            w *= 3
        pen = QPen(col, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        pts = st["pts"]
        if st["mode"] == "Circle":
            p.drawEllipse(QRectF(pts[0], pts[1]).normalized())
        elif st["mode"] == "Arrow":
            a, b = pts
            p.drawLine(a, b)
            ang = math.atan2(b.y() - a.y(), b.x() - a.x())
            head = 18 / z
            for da in (2.6, -2.6):
                p.drawLine(b, QPointF(b.x() + head * math.cos(ang + da), b.y() + head * math.sin(ang + da)))
        elif len(pts) == 1:
            p.drawPoint(pts[0])
        elif st.get("pressures") and len(st["pressures"]) == len(pts):
            prs = st["pressures"]
            for i in range(len(pts) - 1):
                pm = 0.5 * (prs[i] + prs[i + 1])
                spen = QPen(col, max(1.0, w * pm), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                spen.setCosmetic(True)
                p.setPen(spen)
                p.drawLine(pts[i], pts[i + 1])
        else:
            path = QPainterPath(pts[0])
            for q in pts[1:]:
                path.lineTo(q)
            p.drawPath(path)


def draw_ruler_and_template(view, p):
    z = view.transform().m11()
    p.setRenderHint(QPainter.Antialiasing)
    if Ruler.active and Ruler.start is not None and Ruler.end is not None:
        a, b = Ruler.start, Ruler.end
        pen = QPen(QColor("#f59e0b"), 3, Qt.DashLine, Qt.RoundCap)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.drawLine(a, b)
        p.setBrush(QColor("#f59e0b"))
        p.setPen(Qt.NoPen)
        r_dot = 5 / z
        p.drawEllipse(a, r_dot, r_dot)
        p.drawEllipse(b, r_dot, r_dot)

        dist_ft = measure_distance_ft(a, b)
        sq = dist_ft / (Snap.step / UNITS_PER_FT)
        if Snap.unit == "inches":
            label = f"{fmt_distance(dist_ft)}  ({sq:.1f} sq)"
        else:
            label = f"{dist_ft:,.0f} ft  ({sq:.1f} sq)" if dist_ft < 2640 else fmt_len(dist_ft * UNITS_PER_FT)
        # Append vertical & true 3D distance whenever start and end differ meaningfully in height!
        if dist_ft < 2640:
            try:
                from map_canvas.elevation import surface_elevation_ft, measure_distance_3d_ft
                from map_canvas.world_assets import Atlas
                from map_canvas.canvas_items import TokenItem
                sc = view.scene()
                za = surface_elevation_ft(sc, a.x(), a.y(), Atlas.current)
                zb = surface_elevation_ft(sc, b.x(), b.y(), Atlas.current)
                if sc is not None:
                    for pt_chk, is_start in ((a, True), (b, False)):
                        for cand in sc.items(QRectF(pt_chk.x() - 12, pt_chk.y() - 12, 24, 24)):
                            if isinstance(cand, TokenItem) and abs(getattr(cand, "altitude_ft", 0.0)) >= 1.0:
                                if is_start:
                                    za += float(cand.altitude_ft)
                                else:
                                    zb += float(cand.altitude_ft)
                                break
                _, dz_ft, d3_ft = measure_distance_3d_ft(a, b, za, zb)
                if abs(dz_ft) >= 2.5:
                    arrow = "↑" if dz_ft > 0 else "↓"
                    label += f"  |  {arrow} {dz_ft:+.0f} ft · 3D {d3_ft:,.0f} ft"
            except Exception:
                pass
        mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
        p.save()
        p.translate(mid)
        p.scale(1 / z, 1 / z)
        font = QFont()
        font.setBold(True)
        font.setPixelSize(13)
        p.setFont(font)
        fm = QFontMetricsF(font)
        tw = fm.horizontalAdvance(label) + 16
        box = QRectF(-tw / 2, -26, tw, 22)
        p.setBrush(QColor(20, 23, 31, 235))
        p.setPen(QPen(QColor("#f59e0b"), 1.5))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor("#fef3c7"))
        p.drawText(box, Qt.AlignCenter, label)
        p.restore()

    if Template.active and Template.start is not None and Template.end is not None:
        a, b = Template.start, Template.end
        radius_u = QLineF(a, b).length()
        if radius_u < 1:
            radius_u = Template.size_ft * UNITS_PER_FT
        fill = QColor(Template.color)
        fill.setAlpha(65)
        edge = QColor(Template.color)
        edge.setAlpha(220)
        pen = QPen(edge, 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(fill)

        sh = Template.shape
        if sh == "Circle":
            p.drawEllipse(a, radius_u, radius_u)
        elif sh == "Cube":
            side = radius_u
            ang = math.atan2(b.y() - a.y(), b.x() - a.x())
            p.save()
            p.translate(a)
            p.rotate(math.degrees(ang))
            p.drawRect(QRectF(0, -side / 2, side, side))
            p.restore()
        elif sh == "Cone":
            ang = math.atan2(b.y() - a.y(), b.x() - a.x())
            half_ang = math.radians(26.565)
            p1 = QPointF(a.x() + radius_u * math.cos(ang - half_ang), a.y() + radius_u * math.sin(ang - half_ang))
            p2 = QPointF(a.x() + radius_u * math.cos(ang + half_ang), a.y() + radius_u * math.sin(ang + half_ang))
            p.drawPolygon(QPolygonF([a, p1, p2]))
        elif sh == "Line":
            ang = math.atan2(b.y() - a.y(), b.x() - a.x())
            w_u = 5 * UNITS_PER_FT
            p.save()
            p.translate(a)
            p.rotate(math.degrees(ang))
            p.drawRect(QRectF(0, -w_u / 2, radius_u, w_u))
            p.restore()

        label = f"{sh}: {fmt_len(radius_u)}"
        p.save()
        p.translate(b)
        p.scale(1 / z, 1 / z)
        font = QFont()
        font.setBold(True)
        font.setPixelSize(12)
        p.setFont(font)
        fm = QFontMetricsF(font)
        tw = fm.horizontalAdvance(label) + 14
        box = QRectF(10, -10, tw, 20)
        p.setBrush(QColor(20, 23, 31, 230))
        p.setPen(QPen(edge, 1.5))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor("#ffffff"))
        p.drawText(box, Qt.AlignCenter, label)
        p.restore()


def draw_pointer(view, p):
    pos = Pointer.dm if (Pointer.laser and Pointer.dm is not None) else Pointer.tv
    if pos is None:
        return
    z = view.transform().m11()
    p.save()
    p.translate(pos)
    p.scale(1 / z, 1 / z)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(255, 255, 255, 230), 3))
    p.setBrush(QColor(239, 68, 68, 215))
    p.drawEllipse(QPointF(0, 0), 11, 11)
    p.setPen(QPen(QColor(239, 68, 68, 130), 2))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(0, 0), 21, 21)
    p.restore()


# ----------------------------------------------------------------------------- undo commands
class AddCommand(QUndoCommand):
    def __init__(self, scene, items, text="Add"):
        super().__init__(text)
        self.sc, self.items = scene, list(items)

    def _add(self):
        for it in self.items:
            if it.scene() is None:
                self.sc.addItem(it)

    def _remove(self):
        for it in self.items:
            if it.scene() is self.sc:
                self.sc.removeItem(it)

    def redo(self):
        self._add()

    def undo(self):
        self._remove()


class RemoveCommand(AddCommand):
    def __init__(self, scene, items):
        super().__init__(scene, items, "Delete")

    def redo(self):
        self._remove()

    def undo(self):
        self._add()


class MoveCommand(QUndoCommand):
    def __init__(self, moves):
        super().__init__("Move")
        self.moves = moves

    def redo(self):
        for it, _, new in self.moves:
            it.setPos(new)

    def undo(self):
        for it, old, _ in self.moves:
            it.setPos(old)


class EditTokenCommand(QUndoCommand):
    def __init__(self, item, old, new):
        super().__init__("Edit")
        self.item, self.old, self.new = item, old, new

    def redo(self):
        self.item.set_props(self.new)

    def undo(self):
        self.item.set_props(self.old)


class ToggleDoorCommand(QUndoCommand):
    """Undoable door/window open-close toggle that refreshes Line-of-Sight automatically."""
    def __init__(self, door_item, on_change=None):
        kind_lbl = "Door" if getattr(door_item, "is_door", True) else "Window"
        next_lbl = "Close" if getattr(door_item, "is_open", False) else "Open"
        super().__init__(f"{next_lbl} {kind_lbl}")
        self.item = door_item
        self.old_open = bool(door_item.is_open)
        self.new_open = not self.old_open
        self.on_change = on_change

    def _apply(self, val: bool):
        self.item.is_open = val
        self.item.update()
        if callable(self.on_change):
            self.on_change()

    def redo(self):
        self._apply(self.new_open)

    def undo(self):
        self._apply(self.old_open)


class GenerateInteriorCommand(QUndoCommand):
    """Undoable building interior generation: adds/removes generated walls, doors & furniture and restores building state."""
    def __init__(self, scene, building, items, prev_done=False, on_change=None):
        lbl = getattr(building, "label", "") or getattr(building, "kind", "Building")
        super().__init__(f"Generate {lbl} Interior")
        self.sc = scene
        self.building = building
        self.items = list(items)
        self.prev_done = bool(prev_done)
        self.on_change = on_change

    def redo(self):
        for it in self.items:
            if it.scene() is None:
                self.sc.addItem(it)
        self.building.interior_done = True
        self.building.update()
        if callable(self.on_change):
            self.on_change()

    def undo(self):
        for it in self.items:
            if it.scene() is self.sc:
                self.sc.removeItem(it)
        self.building.interior_done = self.prev_done
        self.building.update()
        if callable(self.on_change):
            self.on_change()


