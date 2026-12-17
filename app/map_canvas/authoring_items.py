import math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF,
)
from PySide6.QtWidgets import QGraphicsItem
from core.config import CELL, HAZARD_PRESETS, PIN_CATEGORIES, Zoom, is_player_paint
from core.math_utils import Snap, snap_point_to_grid


_HIDDEN_IN_FOG_FN = None


def _hidden_in_fog(item):
    global _HIDDEN_IN_FOG_FN
    if _HIDDEN_IN_FOG_FN is None:
        from map_canvas.vision import hidden_in_fog as _hif
        _HIDDEN_IN_FOG_FN = _hif
    return _HIDDEN_IN_FOG_FN(item)


def draw_structural_hp_badge(p: QPainter, center: QPointF, hp_cur: int, hp_max: int):
    """Draw a crisp zoom-invariant structural HP badge centered at `center`."""
    if hp_max <= 0:
        return
    wt = p.worldTransform()
    z = math.hypot(wt.m11(), wt.m12())
    if z < 0.14:
        return
    inv_z = 1.0 / max(z, 1e-6)
    p.save()
    p.translate(center)
    p.scale(inv_z, inv_z)

    font = QFont()
    font.setBold(True)
    font.setPixelSize(10)
    p.setFont(font)
    fm = QFontMetricsF(font)
    txt = "BREACHED" if hp_cur <= 0 else f"{hp_cur}/{hp_max} HP"
    tw = fm.horizontalAdvance(txt) + 10
    box = QRectF(-tw / 2.0, -9.0, tw, 17.0)

    ratio = hp_cur / max(1, hp_max)
    if hp_cur <= 0:
        bg, bd, fg = QColor(127, 29, 29, 235), QColor("#ef4444"), QColor("#fecaca")
    elif ratio <= 0.45:
        bg, bd, fg = QColor(120, 53, 15, 235), QColor("#f59e0b"), QColor("#fef3c7")
    else:
        bg, bd, fg = QColor(15, 23, 42, 230), QColor("#38bdf8"), QColor("#e0f2fe")

    p.setPen(QPen(bd, 1.3))
    p.setBrush(bg)
    p.drawRoundedRect(box, 4.0, 4.0)
    p.setPen(fg)
    p.drawText(box, Qt.AlignCenter, txt)
    p.restore()


class HazardItem(QGraphicsItem):
    """Persistent placeable tactical floor hazard (Fire 2x2, Blast 2x2, Bloater Acid 3x3, Smoke 3x3, Noise Ring 12 sq)."""

    def __init__(self, kind: str = "fire", size_sq: int = None, label: str = "", floor: str = "1F"):
        super().__init__()
        preset = HAZARD_PRESETS.get(kind, HAZARD_PRESETS["fire"])
        self.kind = kind if kind in HAZARD_PRESETS else "fire"
        self.shape_kind = preset["shape"]
        self.size_sq = max(1, int(size_sq if size_sq is not None else preset["size_sq"]))
        self.color = QColor(preset["color"])
        self.label = label or preset["name"].split("(")[0].strip()
        self.floor = floor or "1F"
        self.setFlags(
            QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setZValue(7)

    def radius_units(self) -> float:
        if self.shape_kind == "ring":
            return self.size_sq * CELL
        return (self.size_sq * CELL) * 0.5

    def boundingRect(self) -> QRectF:
        r = self.radius_units() + 12.0
        return QRectF(-r, -r, r * 2.0, r * 2.0)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        r = self.radius_units()
        if self.shape_kind == "square":
            path.addRect(-r, -r, r * 2.0, r * 2.0)
        elif self.shape_kind == "ring":
            outer, inner = QPainterPath(), QPainterPath()
            outer.addEllipse(QPointF(0, 0), r + 14.0, r + 14.0)
            inner.addEllipse(QPointF(0, 0), max(8.0, r - 18.0), max(8.0, r - 18.0))
            center_dot = QPainterPath()
            center_dot.addEllipse(QPointF(0, 0), 22.0, 22.0)
            path = outer.subtracted(inner).united(center_dot)
        else:
            path.addEllipse(QPointF(0, 0), r, r)
        return path

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and Snap.on and Snap.dragging:
            return snap_point_to_grid(value)
        return super().itemChange(change, value)

    def to_dict(self) -> dict:
        d = {
            "type": "hazard",
            "kind": self.kind,
            "size_sq": self.size_sq,
            "label": self.label,
            "x": self.pos().x(),
            "y": self.pos().y(),
        }
        if self.floor != "1F":
            d["floor"] = self.floor
        return d

    def paint(self, p: QPainter, option, widget=None):
        on_tv = is_player_paint(widget)
        if on_tv and self.kind != "noise" and _hidden_in_fog(self):
            return
        p.setRenderHint(QPainter.Antialiasing)
        r = self.radius_units()
        c = self.color

        if self.kind == "fire":
            fill = QColor(c)
            fill.setAlpha(95)
            p.setBrush(fill)
            p.setPen(QPen(QColor("#fb923c"), 3.0))
            p.drawRoundedRect(QRectF(-r, -r, r * 2, r * 2), 10, 10)
            # Inner bright ember core
            core = QColor("#fde047")
            core.setAlpha(135)
            p.setBrush(core)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(0, 0), r * 0.55, r * 0.55)
            p.setBrush(QColor(239, 68, 68, 125))
            for ox, oy in ((-0.45, -0.35), (0.42, -0.25), (-0.28, 0.42), (0.35, 0.38)):
                p.drawEllipse(QPointF(r * ox, r * oy), r * 0.28, r * 0.28)

        elif self.kind == "blast":
            fill = QColor("#7f1d1d")
            fill.setAlpha(115)
            p.setBrush(fill)
            p.setPen(QPen(QColor("#ef4444"), 3.0, Qt.DashLine))
            p.drawEllipse(QPointF(0, 0), r, r)
            # Scorched crater & radial cracks
            p.setBrush(QColor(15, 23, 42, 145))
            p.setPen(QPen(QColor("#f97316"), 2.0))
            p.drawEllipse(QPointF(0, 0), r * 0.46, r * 0.46)
            for k in range(8):
                ang = k * (math.pi / 4.0)
                p.drawLine(
                    QPointF(math.cos(ang) * r * 0.48, math.sin(ang) * r * 0.48),
                    QPointF(math.cos(ang) * r * 0.92, math.sin(ang) * r * 0.92),
                )

        elif self.kind == "acid":
            fill = QColor("#65a30d")
            fill.setAlpha(95)
            p.setBrush(fill)
            p.setPen(QPen(QColor("#a3e635"), 2.8))
            p.drawEllipse(QPointF(0, 0), r, r)
            # Toxic bio-bubbles
            p.setBrush(QColor(190, 242, 100, 150))
            p.setPen(QPen(QColor("#365314"), 1.5))
            for ox, oy, br in ((-0.42, -0.22, 0.22), (0.36, -0.30, 0.18), (0.12, 0.34, 0.26), (-0.24, 0.38, 0.14)):
                p.drawEllipse(QPointF(r * ox, r * oy), r * br, r * br)

        elif self.kind == "smoke":
            p.setPen(QPen(QColor(203, 213, 225, 160), 2.2, Qt.DashLine))
            p.setBrush(QColor(148, 163, 184, 130))
            p.drawEllipse(QPointF(0, 0), r, r)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(226, 232, 240, 110))
            for ox, oy, br in ((-0.34, -0.22, 0.42), (0.32, -0.18, 0.38), (0.05, 0.26, 0.44)):
                p.drawEllipse(QPointF(r * ox, r * oy), r * br, r * br)

        else:  # noise ring
            p.setBrush(QColor(250, 204, 21, 22))
            pen = QPen(QColor("#facc15"), 3.2, Qt.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawEllipse(QPointF(0, 0), r, r)
            p.setBrush(Qt.NoBrush)
            inner_pen = QPen(QColor(250, 204, 21, 120), 1.6, Qt.DotLine)
            inner_pen.setCosmetic(True)
            p.setPen(inner_pen)
            p.drawEllipse(QPointF(0, 0), r * 0.5, r * 0.5)
            p.setBrush(QColor("#facc15"))
            p.setPen(QPen(QColor("#111827"), 1.5))
            p.drawEllipse(QPointF(0, 0), 8.0, 8.0)

        # Crisp zoom-invariant label pill (skip in low-res surround buffer to avoid 3x upscaled text)
        wt = p.worldTransform()
        z = math.hypot(wt.m11(), wt.m12())
        if z >= 0.08 and not Zoom.baking_surround:
            inv_z = 1.0 / max(z, 1e-6)
            p.save()
            p.scale(inv_z, inv_z)
            font = QFont()
            font.setBold(True)
            font.setPixelSize(10)
            p.setFont(font)
            fm = QFontMetricsF(font)
            sub = f"{self.label} ({self.size_sq} sq)" if self.shape_kind == "ring" else self.label
            tw = fm.horizontalAdvance(sub) + 12
            box = QRectF(-tw / 2.0, -9.0, tw, 18.0)
            p.setPen(QPen(c, 1.2))
            p.setBrush(QColor(15, 23, 42, 215))
            p.drawRoundedRect(box, 4.0, 4.0)
            p.setPen(QColor("#f8fafc"))
            p.drawText(box, Qt.AlignCenter, sub)
            p.restore()

        if self.isSelected() and not on_tv:
            sel = QPen(QColor("#ffffff"), 2.0, Qt.DashLine)
            sel.setCosmetic(True)
            p.setPen(sel)
            p.setBrush(Qt.NoBrush)
            if self.shape_kind == "square":
                p.drawRect(QRectF(-r, -r, r * 2, r * 2))
            else:
                p.drawEllipse(QPointF(0, 0), r, r)


class PinItem(QGraphicsItem):
    """Clickable zoom-invariant GM Map Pin with DM-only notes and optional Player Screen visibility."""

    def __init__(
        self,
        title: str = "Location Pin",
        notes: str = "",
        category: str = "Note",
        color: str = None,
        visible_to_players: bool = False,
        floor: str = "1F",
    ):
        super().__init__()
        self.title = title or "Location Pin"
        self.notes = notes or ""
        self.category = category if category in PIN_CATEGORIES else "Note"
        self.color = QColor(color or PIN_CATEGORIES.get(self.category, "#f59e0b"))
        self.visible_to_players = bool(visible_to_players)
        self.floor = floor or "1F"
        self.setFlags(
            QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIgnoresTransformations
        )
        self.setZValue(40)

    def boundingRect(self) -> QRectF:
        return QRectF(-95, -42, 190, 62)

    def shape(self) -> QPainterPath:
        p = QPainterPath()
        p.addEllipse(QPointF(0, -18), 14, 14)
        p.addRect(QRectF(-60, 0, 120, 20))
        return p

    def props(self) -> dict:
        return {
            "title": self.title,
            "notes": self.notes,
            "category": self.category,
            "color": self.color.name(),
            "visible_to_players": self.visible_to_players,
            "floor": self.floor,
        }

    def set_props(self, d: dict):
        self.prepareGeometryChange()
        self.title = d.get("title", self.title) or "Location Pin"
        self.notes = d.get("notes", self.notes) or ""
        self.category = d.get("category", self.category)
        self.color = QColor(d.get("color", self.color.name()))
        self.visible_to_players = bool(d.get("visible_to_players", self.visible_to_players))
        if "floor" in d:
            self.floor = d["floor"] or "1F"
        self.update()

    def to_dict(self) -> dict:
        d = {
            "type": "pin",
            "title": self.title,
            "notes": self.notes,
            "category": self.category,
            "color": self.color.name(),
            "visible_to_players": self.visible_to_players,
            "x": self.pos().x(),
            "y": self.pos().y(),
        }
        if self.floor != "1F":
            d["floor"] = self.floor
        return d

    def paint(self, p: QPainter, option, widget=None):
        on_tv = is_player_paint(widget)
        if on_tv and not self.visible_to_players:
            return
        if Zoom.baking_surround:
            return
        # Tuck clustered 'Start:' pins away at macro state/county zoom (world map shows the Starting Town beacon instead)
        cur_z = Zoom.tv if on_tv else Zoom.dm
        is_start_pin = str(self.title).startswith("Start:")
        if cur_z < 0.015 and is_start_pin:
            return
        p.setRenderHint(QPainter.Antialiasing)

        # For GM-only 'Start:' pins on highlighted Starting Town buildings, draw a sleek compact clickable marker
        # so the collision-free numbered Starting Location banners in MapView own the text without double labels!
        if is_start_pin and not on_tv and not self.visible_to_players:
            p.setPen(QPen(QColor("#ffffff") if self.isSelected() else QColor("#0f172a"), 1.8))
            p.setBrush(self.color)
            p.drawEllipse(QPointF(0, 0), 7.5, 7.5)
            p.setPen(QColor("#0f172a"))
            f_i = QFont()
            f_i.setBold(True)
            f_i.setPixelSize(9)
            p.setFont(f_i)
            p.drawText(QRectF(-7.5, -7.5, 15.0, 15.0), Qt.AlignCenter, "i")
            return

        # Teardrop pin anchored at (0, 0)
        pin_path = QPainterPath()
        pin_path.moveTo(0, 0)
        pin_path.cubicTo(-10, -10, -13, -16, -13, -22)
        pin_path.arcTo(QRectF(-13, -35, 26, 26), 180, -180)
        pin_path.cubicTo(13, -16, 10, -10, 0, 0)
        pin_path.closeSubpath()

        # Subtle drop shadow
        p.save()
        p.translate(1.5, 2.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 95))
        p.drawPath(pin_path)
        p.restore()

        border = QColor("#ffffff") if (self.isSelected() and not on_tv) else QColor("#0f172a")
        p.setPen(QPen(border, 2.2 if (self.isSelected() and not on_tv) else 1.6))
        p.setBrush(self.color)
        p.drawPath(pin_path)

        # Center dot (eye ring if visible to players, dark dot if DM-only)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0f172a"))
        p.drawEllipse(QPointF(0, -22), 5.0, 5.0)
        if self.visible_to_players and not on_tv:
            p.setBrush(QColor("#22d3ee"))
            p.drawEllipse(QPointF(0, -22), 2.5, 2.5)

        # Title pill below pin tip
        font = QFont()
        font.setBold(True)
        font.setPixelSize(11)
        p.setFont(font)
        fm = QFontMetricsF(font)
        tag = f"👁 {self.title}" if (self.visible_to_players and not on_tv) else self.title
        txt = fm.elidedText(tag, Qt.ElideRight, 168)
        tw = fm.horizontalAdvance(txt) + 12
        box = QRectF(-tw / 2.0, 2.0, tw, 18.0)
        p.setPen(QPen(self.color, 1.3))
        p.setBrush(QColor(15, 23, 42, 225))
        p.drawRoundedRect(box, 5.0, 5.0)
        p.setPen(QColor("#f8fafc"))
        p.drawText(box, Qt.AlignCenter, txt)
