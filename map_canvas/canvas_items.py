import math
import re
import weakref
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath,
    QPainterPathStroker, QPen, QPixmap,
)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QStyle, QStyleOptionGraphicsItem
from PySide6.QtSvg import QSvgRenderer
from core.config import (
    CELL, UNITS_PER_FT, ROAD_STYLES, BUILDING_KINDS, FENCE_STYLES,
    STATUS_COLORS, TERRAIN, Zoom, Tokens,
)
from core.math_utils import Snap, snap_point_to_grid
from map_canvas.authoring_items import HazardItem, PinItem, draw_structural_hp_badge


_VISION_CLS = None
_HIDDEN_IN_FOG_FN = None
_GET_PROP_ASSET_FN = None
_GET_PROP_PIXMAP_FN = None

_BLD_LABEL_FONT = None
_BLD_LABEL_FM = None
_SEL_DASH_PEN = None
_ROAD_MID_PEN = None
_WALL_DEF_PEN = None
_WALL_SEL_PEN = None
_DOOR_NOTCH_BRUSH = QBrush(QColor("#3a2a1a"))


def _vision():
    global _VISION_CLS
    if _VISION_CLS is None:
        from map_canvas.vision import Vision
        _VISION_CLS = Vision
    return _VISION_CLS


def hidden_in_fog(item):
    global _HIDDEN_IN_FOG_FN
    if _HIDDEN_IN_FOG_FN is None:
        from map_canvas.vision import hidden_in_fog as _hif
        _HIDDEN_IN_FOG_FN = _hif
    return _HIDDEN_IN_FOG_FN(item)


def get_prop_asset(kind):
    global _GET_PROP_ASSET_FN
    if _GET_PROP_ASSET_FN is None:
        from map_canvas.world_assets import get_prop_asset as _gpa
        _GET_PROP_ASSET_FN = _gpa
    return _GET_PROP_ASSET_FN(kind)


def get_prop_pixmap(kind):
    global _GET_PROP_PIXMAP_FN
    if _GET_PROP_PIXMAP_FN is None:
        from map_canvas.world_assets import get_prop_pixmap as _gpp
        _GET_PROP_PIXMAP_FN = _gpp
    return _GET_PROP_PIXMAP_FN(kind)


def _shared_pens():
    global _SEL_DASH_PEN, _ROAD_MID_PEN, _WALL_DEF_PEN, _WALL_SEL_PEN, _BLD_LABEL_FONT, _BLD_LABEL_FM
    if _SEL_DASH_PEN is None:
        _SEL_DASH_PEN = QPen(QColor("#f59e0b"), 2, Qt.DashLine)
        _SEL_DASH_PEN.setCosmetic(True)
        _ROAD_MID_PEN = QPen(QColor("#f3efe0"), 2, Qt.DashLine)
        _ROAD_MID_PEN.setCosmetic(True)
        _WALL_DEF_PEN = QPen(QColor("#2b2b2b"), 3)
        _WALL_DEF_PEN.setCosmetic(True)
        _WALL_SEL_PEN = QPen(QColor("#f59e0b"), 3)
        _WALL_SEL_PEN.setCosmetic(True)
        _BLD_LABEL_FONT = QFont()
        _BLD_LABEL_FONT.setBold(True)
        _BLD_LABEL_FONT.setPixelSize(12)
        _BLD_LABEL_FM = QFontMetricsF(_BLD_LABEL_FONT)
    return _SEL_DASH_PEN, _ROAD_MID_PEN, _WALL_DEF_PEN, _WALL_SEL_PEN, _BLD_LABEL_FONT, _BLD_LABEL_FM


# ----------------------------------------------------------------------------- items
class PlayerSafe:
    def paint(self, p, option, widget=None):
        if widget is not None and widget.property("player_view"):
            if hidden_in_fog(self):
                return
            option = QStyleOptionGraphicsItem(option)
            option.state &= ~QStyle.State_Selected
        super().paint(p, option, widget)


class Snappy:
    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and Snap.on and Snap.dragging:
            return snap_point_to_grid(value)
        return super().itemChange(change, value)


class UnderlayItem(QGraphicsItem):
    def __init__(self, img_path, w, h, opacity=1.0):
        super().__init__()
        self.img_path = str(img_path)
        self.w, self.h = float(w), float(h)
        self.opacity_val = float(opacity)
        self._pix = QPixmap(self.img_path)
        self.setZValue(-20)
        self.setAcceptedMouseButtons(Qt.NoButton)

    def boundingRect(self):
        return QRectF(0, 0, self.w, self.h)

    def paint(self, p, option, widget=None):
        if self._pix.isNull():
            return
        p.save()
        p.setOpacity(self.opacity_val)
        p.drawPixmap(QRectF(0, 0, self.w, self.h), self._pix, QRectF(self._pix.rect()))
        p.restore()

    def to_dict(self):
        return {"type": "underlay", "path": self.img_path, "w": self.w, "h": self.h,
                "opacity": self.opacity_val, "x": self.pos().x(), "y": self.pos().y()}


class StrokeItem(PlayerSafe, QGraphicsPathItem):
    def __init__(self, pts, color, width, fill=False):
        super().__init__()
        self.pts = [QPointF(p) for p in pts]
        self.color, self.width, self.fill = QColor(color), width, fill
        self.floor = "1F"
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)
        self.setZValue(5)
        self.rebuild()

    def rebuild(self):
        path = QPainterPath()
        if self.pts:
            path.moveTo(self.pts[0])
            for p in self.pts[1:]:
                path.lineTo(p)
        self.setPath(path)
        self.setPen(QPen(self.color, self.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if self.fill:
            c = QColor(self.color)
            c.setAlpha(70)
            self.setBrush(QBrush(c))
        else:
            self.setBrush(Qt.NoBrush)

    def add_point(self, p):
        self.pts.append(QPointF(p))
        path = self.path()
        path.lineTo(p)
        self.setPath(path)

    def to_dict(self):
        d = {"type": "stroke", "color": self.color.name(), "width": self.width, "fill": self.fill,
             "x": self.pos().x(), "y": self.pos().y(), "pts": [[p.x(), p.y()] for p in self.pts]}
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d


class TokenItem(Snappy, QGraphicsItem):
    snap = True
    _instances = weakref.WeakSet()

    def __init__(self, name, initials, color, size=1, player=False, vision_mod=0,
                 statuses=None, aura_ft=0, aura_color="#3b82f6", image_path="",
                 ruleset="", category="", profile_name="", profile=None,
                 light_ft=0, light_cone=360, facing=0.0, light_color="#fef08a",
                 altitude_ft=0.0):
        super().__init__()
        TokenItem._instances.add(self)
        self.name, self.initials, self.color, self.size = name, initials, QColor(color), size
        self.player, self.vision_mod = player, vision_mod
        self.statuses = list(statuses) if statuses else []
        self.aura_ft = int(aura_ft)
        self.aura_color = QColor(aura_color)
        self.light_ft = max(0, int(light_ft or 0))
        self.light_cone = max(15, min(360, int(light_cone or 360)))
        self.facing = float(facing or 0.0) % 360.0
        self.light_color = QColor(light_color or "#fef08a")
        self.altitude_ft = float(altitude_ft or 0.0)
        self.image_path = image_path or ""
        self.ruleset = ruleset or ""
        self.category = category or ""
        self.profile_name = profile_name or ""
        self.profile = dict(profile) if isinstance(profile, dict) else {}
        self.floor = "1F"
        self._pix = QPixmap(self.image_path) if self.image_path else QPixmap()
        self._D = self.enlarged()
        self._brect = self._compute_brect()
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(10)

    def props(self):
        return {"name": self.name, "initials": self.initials, "color": self.color.name(), "size": self.size,
                "player": self.player, "vision_mod": self.vision_mod, "statuses": list(self.statuses),
                "aura_ft": self.aura_ft, "aura_color": self.aura_color.name(),
                "light_ft": self.light_ft, "light_cone": self.light_cone,
                "facing": self.facing, "light_color": self.light_color.name(),
                "altitude_ft": self.altitude_ft,
                "image_path": self.image_path,
                "ruleset": self.ruleset, "category": self.category,
                "profile_name": self.profile_name, "profile": dict(self.profile)}

    def set_props(self, d):
        self.prepareGeometryChange()
        self.name, self.initials, self.size = d["name"], d["initials"], d["size"]
        self.player, self.vision_mod = d.get("player", False), d.get("vision_mod", 0)
        self.color = QColor(d["color"])
        self.statuses = list(d.get("statuses", []))
        self.aura_ft = int(d.get("aura_ft", 0))
        self.aura_color = QColor(d.get("aura_color", "#3b82f6"))
        self.light_ft = max(0, int(d.get("light_ft", self.light_ft) or 0))
        self.light_cone = max(15, min(360, int(d.get("light_cone", self.light_cone) or 360)))
        self.facing = float(d.get("facing", self.facing) or 0.0) % 360.0
        self.light_color = QColor(d.get("light_color", self.light_color.name()) or "#fef08a")
        self.altitude_ft = float(d.get("altitude_ft", self.altitude_ft) or 0.0)
        self.image_path = d.get("image_path", "")
        self.ruleset = d.get("ruleset", self.ruleset)
        self.category = d.get("category", self.category)
        self.profile_name = d.get("profile_name", self.profile_name)
        if "profile" in d and isinstance(d["profile"], dict):
            self.profile = dict(d["profile"])
        self._pix = QPixmap(self.image_path) if self.image_path else QPixmap()
        self._D = self.enlarged()
        self._brect = self._compute_brect()
        self.update()

    def to_dict(self):
        d = {"type": "token", "x": self.pos().x(), "y": self.pos().y()}
        d.update(self.props())
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d

    def circle(self):
        d = self.size * CELL
        return QRectF(3, 3, d - 6, d - 6)

    def center(self):
        d = self.size * CELL
        return QPointF(self.pos().x() + d / 2, self.pos().y() + d / 2)

    def enlarged(self):
        d = self.size * CELL
        tv = Tokens.min_tv / Zoom.tv if Zoom.tv > 0 else 0
        return max(d, Tokens.min_dm / max(Zoom.dm, 1e-9), tv)

    def _compute_brect(self):
        d, D = self.size * CELL, self._D
        aura_r = (d / 2 + self.aura_ft * UNITS_PER_FT) if self.aura_ft > 0 else 0
        half = max(D / 2, aura_r)
        return QRectF(d / 2 - half - CELL / 2 - 4, d / 2 - half - 4, half * 2 + CELL + 8, half * 2 + 28)

    def refresh_geometry(self):
        big = self.enlarged()
        if abs(big - self._D) > 1e-6:
            self.prepareGeometryChange()
            self._D = big
            self._brect = self._compute_brect()
            self.update()

    def boundingRect(self):
        return self._brect

    def shape(self):
        p = QPainterPath()
        d = self.size * CELL
        k = self._D / d
        p.addEllipse(QPointF(d / 2, d / 2), (d / 2 - 3) * k, (d / 2 - 3) * k)
        return p

    def paint(self, p, option, widget=None):
        on_tv = widget is not None and widget.property("player_view")
        # Hide non-player infected/NPC tokens at wide state/county macro zoom (party tokens always stay visible!)
        if not self.player and (Zoom.tv if on_tv else Zoom.dm) < 0.015:
            return
        if (on_tv and _vision().fog_on and not self.player
                and not _vision().visible.contains(self.center())):
            return
        p.setRenderHint(QPainter.Antialiasing)
        d = self.size * CELL
        c = QPointF(d / 2, d / 2)
        if self.aura_ft > 0:
            ar = d / 2 + self.aura_ft * UNITS_PER_FT
            ac = QColor(self.aura_color)
            ac.setAlpha(45)
            p.setBrush(ac)
            ac_border = QColor(self.aura_color)
            ac_border.setAlpha(180)
            pen = QPen(ac_border, 2, Qt.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawEllipse(c, ar, ar)
        z = p.worldTransform().m11()
        k = max(1.0, (Tokens.min_tv if on_tv else Tokens.min_dm) / (d * z))
        p.save()
        if k > 1.0:
            p.translate(c)
            p.scale(k, k)
            p.translate(-c)
        r = self.circle()
        edge = QColor("#f59e0b") if self.isSelected() and not on_tv else self.color.darker(170)
        p.setPen(QPen(edge, 3))
        p.setBrush(self.color)
        p.drawEllipse(r)
        if not self._pix.isNull():
            p.save()
            clip = QPainterPath()
            clip.addEllipse(r.adjusted(1.5, 1.5, -1.5, -1.5))
            p.setClipPath(clip)
            p.drawPixmap(r.toRect(), self._pix)
            p.restore()
        else:
            lum = 0.299 * self.color.red() + 0.587 * self.color.green() + 0.114 * self.color.blue()
            p.setPen(QColor("#111") if lum > 150 else QColor("#fff"))
            if self.initials:
                font = QFont()
                font.setBold(True)
                px = int(r.height() * 0.42)
                font.setPixelSize(px)
                while px > 6 and QFontMetricsF(font).horizontalAdvance(self.initials) > r.width() * 0.8:
                    px -= 1
                    font.setPixelSize(px)
                p.setFont(font)
                p.drawText(r, Qt.AlignCenter, self.initials)
        if self.player:
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r.adjusted(5, 5, -5, -5))
        if self.light_ft > 0 and self.light_cone < 360:
            # Directional flashlight / headlamp facing arrow on token rim
            ang = math.radians(self.facing)
            rad = r.width() * 0.5 + 3.0
            tip = QPointF(c.x() + math.cos(ang) * (rad + 7.0), c.y() + math.sin(ang) * (rad + 7.0))
            left = QPointF(c.x() + math.cos(ang - 0.32) * (rad - 1.0), c.y() + math.sin(ang - 0.32) * (rad - 1.0))
            right = QPointF(c.x() + math.cos(ang + 0.32) * (rad - 1.0), c.y() + math.sin(ang + 0.32) * (rad - 1.0))
            tri = QPainterPath()
            tri.moveTo(tip)
            tri.lineTo(left)
            tri.lineTo(right)
            tri.closeSubpath()
            p.setPen(QPen(QColor("#0f172a"), 1.5))
            p.setBrush(self.light_color)
            p.drawPath(tri)
        if self.statuses:
            rad = r.width() / 2
            dot_r = max(4.0, rad * 0.17)
            for idx, st_name in enumerate(self.statuses[:6]):
                ang = -math.pi / 4 + idx * 0.48
                dx = c.x() + rad * math.cos(ang)
                dy = c.y() + rad * math.sin(ang)
                p.setPen(QPen(QColor("#111827"), 1.5))
                p.setBrush(QColor(STATUS_COLORS.get(st_name, "#ffffff")))
                p.drawEllipse(QPointF(dx, dy), dot_r, dot_r)
        if abs(getattr(self, "altitude_ft", 0.0)) >= 1.0 and k == 1.0:
            afont = QFont()
            afont.setBold(True)
            afont.setPixelSize(11)
            p.setFont(afont)
            afm = QFontMetricsF(afont)
            atxt = f"{self.altitude_ft:+.0f} ft"
            aw = afm.horizontalAdvance(atxt) + 10
            abox = QRectF((d - aw) / 2, -18, aw, 16)
            p.setPen(QPen(QColor("#f59e0b"), 1.2))
            p.setBrush(QColor(15, 23, 42, 225))
            p.drawRoundedRect(abox, 4, 4)
            p.setPen(QColor("#fde68a"))
            p.drawText(abox, Qt.AlignCenter, atxt)
        if self.name and k == 1.0:
            font = QFont()
            font.setPixelSize(13)
            p.setFont(font)
            fm = QFontMetricsF(font)
            text = fm.elidedText(self.name, Qt.ElideRight, d + CELL - 14)
            w = fm.horizontalAdvance(text) + 10
            box = QRectF((d - w) / 2, d + 2, w, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 215))
            p.drawRoundedRect(box, 5, 5)
            p.setPen(QColor("#111"))
            p.drawText(box, Qt.AlignCenter, text)
        p.restore()


ENV_FLAGS = (QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)


class PolyItem(PlayerSafe, QGraphicsPathItem):
    kind = ""
    def __init__(self, pts, style, width=0):
        super().__init__()
        self.pts, self.style, self.width = [QPointF(p) for p in pts], style, width
        self.floor = "1F"
        self.setFlags(ENV_FLAGS)
        self.rebuild()

    def rebuild(self):
        path = QPainterPath()
        path.moveTo(self.pts[0])
        for p in self.pts[1:]:
            path.lineTo(p)
        self.setPath(path)
        self.style_pen()

    def to_dict(self):
        d = {"type": self.kind, "style": self.style, "width": self.width,
             "x": self.pos().x(), "y": self.pos().y(), "pts": [[p.x(), p.y()] for p in self.pts]}
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d


class RoadItem(PolyItem):
    kind = "road"
    _STYLE_ALIASES = {
        "Asphalt": "Paved",
    }

    def __init__(self, pts, style="Paved", width=20):
        super().__init__(pts, self._resolve_style_name(style), width)
        self.setZValue(-5)

    @classmethod
    def _resolve_style_name(cls, style):
        key = cls._STYLE_ALIASES.get(style, style)
        if key in ROAD_STYLES:
            return key
        if "Paved" in ROAD_STYLES:
            return "Paved"
        return next(iter(ROAD_STYLES))

    def _road_style(self):
        resolved = self._resolve_style_name(self.style)
        if resolved != self.style:
            self.style = resolved
        return ROAD_STYLES[resolved]

    def to_dict(self):
        d = super().to_dict()
        d["width_ft"] = d.pop("width")
        return d

    def style_pen(self):
        st = self._road_style()
        self._st_color = QColor(st[0])
        self._st_dashed = bool(st[1])
        self._cached_w_key = None
        self._cached_road_pen = None
        self.setPen(QPen(self._st_color, self.width * UNITS_PER_FT,
                         Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        self.setBrush(Qt.NoBrush)

    def paint(self, p, option, widget=None):
        on_tv = widget is not None and widget.property("player_view")
        cur_z = Zoom.tv if on_tv else Zoom.dm
        if cur_z < 0.014:
            return
        st_color = getattr(self, "_st_color", None)
        if st_color is None:
            st = self._road_style()
            st_color = self._st_color = QColor(st[0])
            self._st_dashed = bool(st[1])
            self._cached_w_key = None
            self._cached_road_pen = None
        z = p.worldTransform().m11()
        p.setBrush(Qt.NoBrush)
        w = max(self.width * UNITS_PER_FT, 3.0 / max(1e-6, z))
        w_key = round(w, 1)
        if self._cached_w_key != w_key or self._cached_road_pen is None:
            self._cached_w_key = w_key
            self._cached_road_pen = QPen(st_color, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(self._cached_road_pen)
        path = self.path()
        p.drawPath(path)
        sel_pen, mid_pen, *_ = _shared_pens()
        if self.isSelected() and not (widget is not None and widget.property("player_view")):
            p.setPen(sel_pen)
            p.drawPath(self.shape())
        if self._st_dashed and self.width * UNITS_PER_FT * z >= 6.0:
            p.setPen(mid_pen)
            p.drawPath(path)


class FenceItem(PolyItem):
    kind = "fence"
    def __init__(self, pts, style="Wood", width=1, hp_max=0, hp_cur=None):
        super().__init__(pts, style, width or 1)
        self.hp_max = max(0, int(hp_max or 0))
        self.hp_cur = max(0, int(self.hp_max if hp_cur is None else hp_cur))
        self.setZValue(3)

    def set_fortification(self, hp: int):
        self.hp_max = max(0, int(hp))
        self.hp_cur = self.hp_max
        self.update()

    def apply_damage(self, dmg: int) -> bool:
        if self.hp_max <= 0:
            return False
        self.hp_cur = max(0, self.hp_cur - int(dmg))
        self.update()
        return self.hp_cur <= 0

    def repair(self):
        if self.hp_max > 0:
            self.hp_cur = self.hp_max
            self.update()

    def to_dict(self):
        d = super().to_dict()
        if self.hp_max > 0:
            d["hp_max"] = self.hp_max
            d["hp_cur"] = self.hp_cur
        return d

    def style_pen(self):
        color, w = FENCE_STYLES[self.style]
        self.setPen(QPen(QColor(color), w * self.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        self.setBrush(Qt.NoBrush)

    def boundingRect(self):
        m = max(24, 6 * self.width)
        return super().boundingRect().adjusted(-m, -m, m, m)

    def shape(self):
        st = QPainterPathStroker()
        st.setWidth(max(self.pen().widthF(), 14 * self.width))
        return st.createStroke(self.path())

    def paint(self, p, option, widget=None):
        on_tv = widget is not None and widget.property("player_view")
        if (Zoom.tv if on_tv else Zoom.dm) < 0.025:
            return
        if on_tv and hidden_in_fog(self):
            return
        p.setRenderHint(QPainter.Antialiasing)
        if self.hp_max > 0 and self.hp_cur <= 0:
            breach_pen = QPen(QColor("#ef4444"), max(3, self.pen().widthF() * 0.7), Qt.DashLine, Qt.RoundCap)
            p.setPen(breach_pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(self.path())
        else:
            super().paint(p, option, widget)
            if self.style == "Wood":
                n = max(1, round(self.path().length() / (CELL / 2 * self.width)))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#4a2f17"))
                for i in range(n + 1):
                    p.drawEllipse(self.path().pointAtPercent(i / n), 4 * self.width, 4 * self.width)
            elif self.style == "Stone wall":
                p.setPen(QPen(QColor("#bdbdbd"), 4 * self.width, Qt.SolidLine, Qt.RoundCap))
                p.drawPath(self.path())
        if self.hp_max > 0 and self.path().length() > 0:
            draw_structural_hp_badge(p, self.path().pointAtPercent(0.5), self.hp_cur, self.hp_max)


class DoorWallItem(QGraphicsPathItem):
    def __init__(self, pts, kind="door", is_open=False, is_door=None, hp_max=0, hp_cur=None):
        super().__init__()
        self.pts = [QPointF(p) for p in pts]
        if is_door is not None and kind == "door":
            self.kind = "door" if is_door else "wall"
        else:
            self.kind = kind if kind in ("door", "window", "wall") else "door"
        self.is_open = bool(is_open)
        self.hp_max = max(0, int(hp_max or 0))
        self.hp_cur = max(0, int(self.hp_max if hp_cur is None else hp_cur))
        self.floor = "1F"
        self.setFlags(ENV_FLAGS)
        self.setZValue(6)
        self.rebuild()

    def set_fortification(self, hp: int):
        self.hp_max = max(0, int(hp))
        self.hp_cur = self.hp_max
        self.update()

    def apply_damage(self, dmg: int) -> bool:
        if self.hp_max <= 0:
            return False
        self.hp_cur = max(0, self.hp_cur - int(dmg))
        breached = self.hp_cur <= 0
        if breached and self.interactive:
            self.is_open = True
        self.update()
        return breached

    def repair(self):
        if self.hp_max > 0:
            self.hp_cur = self.hp_max
            self.update()

    @property
    def is_door(self):
        return self.kind == "door"
    @property
    def is_window(self):
        return self.kind == "window"
    @property
    def interactive(self):
        return self.kind in ("door", "window")

    def blocks_vision(self):
        return self.kind == "wall" or (self.kind == "door" and not self.is_open)

    def rebuild(self):
        path = QPainterPath()
        if self.pts:
            path.moveTo(self.pts[0])
            for p in self.pts[1:]:
                path.lineTo(p)
        self.setPath(path)
        self.setPen(QPen(QColor("#f59e0b"), 8))
        self._brect = super().boundingRect().adjusted(-28, -24, 28, 24)

    def boundingRect(self):
        return self._brect

    def shape(self):
        st = QPainterPathStroker()
        st.setWidth(18)
        return st.createStroke(self.path())

    def toggle(self):
        if self.interactive:
            self.is_open = not self.is_open
            self.update()

    def to_dict(self):
        d = {"type": "doorwall", "kind": self.kind, "is_door": self.is_door, "is_open": self.is_open,
             "x": self.pos().x(), "y": self.pos().y(), "pts": [[p.x(), p.y()] for p in self.pts]}
        if self.hp_max > 0:
            d["hp_max"] = self.hp_max
            d["hp_cur"] = self.hp_cur
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d

    def paint(self, p, option, widget=None):
        on_tv = widget is not None and widget.property("player_view")
        if (Zoom.tv if on_tv else Zoom.dm) < 0.025:
            return
        if on_tv and hidden_in_fog(self):
            return
        p.setRenderHint(QPainter.Antialiasing)
        breached = (self.hp_max > 0 and self.hp_cur <= 0)
        if self.kind == "door":
            color = QColor("#ef4444") if breached else (QColor("#22c55e") if self.is_open else QColor("#f59e0b"))
            style = Qt.DashLine if (self.is_open or breached) else Qt.SolidLine
            p.setPen(QPen(color, 7, style, Qt.RoundCap))
            p.drawPath(self.path())
        elif self.kind == "window":
            p.setPen(QPen(QColor("#7f1d1d") if breached else QColor("#1e293b"), 7, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(self.path())
            glass_style = Qt.DashLine if (self.is_open or breached) else Qt.SolidLine
            p.setPen(QPen(QColor("#ef4444") if breached else QColor("#38bdf8"), 3.5, glass_style, Qt.RoundCap))
            p.drawPath(self.path())
        else:
            if on_tv:
                return
            p.setPen(QPen(QColor("#60a5fa"), 5, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(self.path())
        if self.hp_max > 0 and self.path().length() > 0 and (self.isSelected() or self.hp_cur < self.hp_max or not on_tv):
            draw_structural_hp_badge(p, self.path().pointAtPercent(0.5), self.hp_cur, self.hp_max)
        if self.isSelected() and not on_tv:
            sel = QPen(QColor("#ffffff"), 2, Qt.DashLine)
            sel.setCosmetic(True)
            p.setPen(sel)
            p.drawPath(self.shape())


BUILDING_STATUS_STYLES = {
    "Looted": ("#64748b", "✓ LOOTED", "#cbd5e1"),
    "Searched": ("#94a3b8", "? SEARCHED", "#e2e8f0"),
    "Barricaded": ("#f59e0b", "🛡 BARRICADED", "#fef3c7"),
    "Safehouse": ("#10b981", "★ SAFEHOUSE", "#d1fae5"),
    "Cleared": ("#38bdf8", "✓ CLEARED", "#e0f2fe"),
}


class BuildingItem(QGraphicsItem):
    def __init__(self, kind, w, h, label="", interior_done=False, zone="", angle=0.0, height_ft=0.0,
                 start_zone_job="", start_zone_color="", status_tag=""):
        super().__init__()
        self.kind, self.w, self.h, self.label = kind, w, h, label
        self.zone = zone or ""
        self.angle = float(angle or 0.0)
        self.height_ft = float(height_ft or 0.0)
        self.interior_done = bool(interior_done)
        self.start_zone_job = str(start_zone_job or "")
        self.start_zone_color = str(start_zone_color or "")
        self.status_tag = str(status_tag or "")
        self.has_player_inside = False
        self.floor = "1F"
        self._brect = QRectF(-22.0, -22.0, w + 44.0, h + 44.0) if self.start_zone_job else QRectF(-4.0, -4.0, w + 8.0, h + 8.0)
        self.setFlags(ENV_FLAGS)
        self.setZValue(2)
        if abs(self.angle) > 1e-4:
            self.setTransformOriginPoint(w / 2.0, h / 2.0)
            self.setRotation(self.angle)

    def world_corners(self):
        if abs(self.angle) <= 1e-4:
            p = self.pos()
            x, y = p.x(), p.y()
            w, h = self.w, self.h
            return ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
        pts = [
            self.mapToScene(QPointF(0.0, 0.0)),
            self.mapToScene(QPointF(self.w, 0.0)),
            self.mapToScene(QPointF(self.w, self.h)),
            self.mapToScene(QPointF(0.0, self.h)),
        ]
        return ((pts[0].x(), pts[0].y()), (pts[1].x(), pts[1].y()),
                (pts[2].x(), pts[2].y()), (pts[3].x(), pts[3].y()))

    def contains_scene_point(self, pt: QPointF) -> bool:
        if abs(self.angle) <= 1e-4:
            p = self.pos()
            lx = pt.x() - p.x()
            ly = pt.y() - p.y()
            return 0.0 <= lx <= self.w and 0.0 <= ly <= self.h
        lp = self.mapFromScene(pt)
        return 0.0 <= lp.x() <= self.w and 0.0 <= lp.y() <= self.h

    def props(self):
        return {"kind": self.kind, "label": self.label, "zone": self.zone, "angle": self.angle, "height_ft": self.height_ft}

    def set_props(self, d):
        self.kind, self.label = d["kind"], d["label"]
        if "zone" in d:
            self.zone = d["zone"] or ""
        if "angle" in d:
            self.angle = float(d["angle"] or 0.0)
            if abs(self.angle) > 1e-4:
                self.setTransformOriginPoint(self.w / 2.0, self.h / 2.0)
            self.setRotation(self.angle)
        if "height_ft" in d:
            self.height_ft = float(d["height_ft"] or 0.0)
        self._refresh_paint_cache()
        self.update()

    def set_rect(self, r):
        self.prepareGeometryChange()
        self.setPos(r.topLeft())
        self.w, self.h = r.width(), r.height()
        self.setTransformOriginPoint(self.w / 2.0, self.h / 2.0)
        self._refresh_geom_cache()

    def _refresh_geom_cache(self):
        w, h = self.w, self.h
        self._brect = QRectF(-22.0, -22.0, w + 44.0, h + 44.0) if self.start_zone_job else QRectF(-4.0, -4.0, w + 8.0, h + 8.0)
        self._r_full = QRectF(0, 0, w, h)
        if w >= h:
            self._r_half1 = QRectF(0, 0, w, h * 0.5)
            self._r_half2 = QRectF(0, h * 0.5, w, h * 0.5)
            self._ridge_line = QLineF(8, h * 0.5, w - 8, h * 0.5)
        else:
            self._r_half1 = QRectF(0, 0, w * 0.5, h)
            self._r_half2 = QRectF(w * 0.5, 0, w * 0.5, h)
            self._ridge_line = QLineF(w * 0.5, 8, w * 0.5, h - 8)
        self._r_door = QRectF(w * 0.5 - 20, h - 6, 40, 12) if w >= 60 else None
        self._elided_cache = None

    def to_dict(self):
        d = {"type": "building", "kind": self.kind, "label": self.label, "zone": self.zone,
             "angle": self.angle, "w": self.w, "h": self.h, "interior_done": self.interior_done,
             "x": self.pos().x(), "y": self.pos().y()}
        if getattr(self, "height_ft", 0.0) > 0.0:
            d["height_ft"] = self.height_ft
        if getattr(self, "start_zone_job", ""):
            d["start_zone_job"] = self.start_zone_job
            if getattr(self, "start_zone_color", ""):
                d["start_zone_color"] = self.start_zone_color
        if getattr(self, "status_tag", ""):
            d["status_tag"] = self.status_tag
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d

    def boundingRect(self):
        return self._brect

    def shape(self):
        p = QPainterPath()
        p.addRect(0, 0, self.w, self.h)
        return p

    _KIND_COLORS = {
        "house": "#a85d3c",
        "duplex": "#9c563a",
        "apartments": "#7d5448",
        "cottage": "#a86540",
        "hab": "#5e6d7e",
        "shop": "#4f6d8f",
        "market": "#4b6f8f",
        "clinic": "#58899c",
        "pharmacy": "#4e8396",
        "medbay": "#58899c",
        "police": "#3f5878",
        "gun_shop": "#4e5b6e",
        "fire_station": "#963d3d",
        "hardware": "#946f3c",
        "gas_station": "#8f753a",
        "smith": "#755a45",
        "relay": "#4d6b7a",
        "inn": "#8a6a3b",
        "tavern": "#8a6239",
        "hall": "#7c6748",
        "shrine": "#7a7890",
        "barn": "#943d3d",
        "granary": "#9c6d3b",
        "warehouse": "#6d737d",
        "depot": "#646c78",
        "bunker": "#58606a",
        "hangar": "#5f6874",
    }

    _KIND_COLOR_ALIASES = {
        "house": "House",
        "duplex": "House",
        "apartments": "House",
        "cottage": "House",
        "hab": "House",
        "shop": "Shop",
        "market": "Shop",
        "clinic": "Shop",
        "pharmacy": "Shop",
        "police": "Shop",
        "gun_shop": "Shop",
        "hardware": "Shop",
        "gas_station": "Shop",
        "fire_station": "Shop",
        "smith": "Shop",
        "medbay": "Shop",
        "relay": "Shop",
        "inn": "Inn",
        "tavern": "Inn",
        "hall": "Inn",
        "shrine": "Inn",
        "barn": "Barn",
        "granary": "Barn",
        "warehouse": "Warehouse",
        "depot": "Warehouse",
        "bunker": "Warehouse",
        "hangar": "Warehouse",
    }

    def _base_color(self):
        if self.kind in BUILDING_KINDS:
            return QColor(BUILDING_KINDS[self.kind])
        key = str(self.kind).lower()
        if key in self._KIND_COLORS:
            return QColor(self._KIND_COLORS[key])
        alias = self._KIND_COLOR_ALIASES.get(key)
        if alias and alias in BUILDING_KINDS:
            return QColor(BUILDING_KINDS[alias])
        return QColor("#888888")

    def _refresh_paint_cache(self):
        base = self._base_color()
        self._c_base = base
        self._c_light = base.lighter(115)
        self._c_dark = base.darker(115)
        self._c_ridge_pen = QPen(base.darker(160), 1.5)
        self._c_ridge_pen.setCosmetic(True)
        lum = 0.299 * base.red() + 0.587 * base.green() + 0.114 * base.blue()
        self._c_label_pen = QPen(QColor("#111") if lum > 150 else QColor("#fff"))
        self._elided_cache = None

    def paint(self, p, option, widget=None):
        on_tv = widget is not None and widget.property("player_view")
        cur_z = Zoom.tv if on_tv else Zoom.dm
        # Macro state/county overview LOD cull: sub-pixel buildings are represented by draw_world town footprints
        if cur_z < 0.014 and (on_tv or not self.start_zone_job):
            return
        if on_tv and hidden_in_fog(self):
            return
        if not hasattr(self, "_c_base"):
            self._refresh_paint_cache()
        if not hasattr(self, "_r_full"):
            self._refresh_geom_cache()

        # Fast mid-zoom LOD path (town overview 0.014..0.075): 2 Qt calls instead of 14 for ordinary roofs!
        if cur_z < 0.075 and not self.has_player_inside and not self.start_zone_job and not self.status_tag and not (self.isSelected() and not on_tv):
            p.fillRect(self._r_full, self._c_base)
            _, _, wall_def, _, _, _ = _shared_pens()
            p.setBrush(Qt.NoBrush)
            p.setPen(wall_def)
            p.drawRect(self._r_full)
            return

        w, h = self.w, self.h
        wt = p.worldTransform()
        z = max(1e-6, math.hypot(wt.m11(), wt.m12()))
        p.setPen(Qt.NoPen)

        vis = _vision()
        local_vis = None
        peering_in = False
        # Only carve window-peeking roof clips on buildings that actually have generated interiors/windows!
        if (not self.has_player_inside) and self.interior_done and vis.fog_on and not vis.visible_bbox.isEmpty():
            # Ultra-fast AABB early-out rejects ~98% of buildings without touching QPainterPath!
            if vis.visible_bbox.intersects(self.sceneBoundingRect()):
                if abs(self.angle) > 1e-4:
                    inv_tf, ok = self.sceneTransform().inverted()
                    local_vis = inv_tf.map(vis.visible) if ok else vis.visible.translated(-self.pos())
                else:
                    local_vis = vis.visible.translated(-self.pos())
                peering_in = local_vis.intersects(QRectF(2, 2, max(1.0, w - 4), max(1.0, h - 4)))

        if self.has_player_inside or peering_in:
            canon = self._KIND_COLOR_ALIASES.get(str(self.kind).lower(), self.kind)
            floor_col = QColor("#3b2f26") if canon in ("House", "Inn", "Shop", "Barn") else QColor("#374151")
            p.fillRect(self._r_full, floor_col)
            plank_pen = QPen(floor_col.darker(125), 1)
            plank_pen.setCosmetic(True)
            p.setPen(plank_pen)
            step_p = 2.5 * UNITS_PER_FT
            y_p = step_p
            while y_p < h:
                p.drawLine(QLineF(0, y_p, w, y_p))
                y_p += step_p

        if not self.has_player_inside:
            if peering_in:
                p.save()
                roof_clip = QPainterPath()
                roof_clip.addRect(self._r_full)
                p.setClipPath(roof_clip.subtracted(local_vis))
            p.fillRect(self._r_half1, self._c_light)
            p.fillRect(self._r_half2, self._c_dark)
            if min(w, h) * z >= 10.0:
                p.setPen(self._c_ridge_pen)
                p.drawLine(self._ridge_line)
            if peering_in:
                p.restore()

        _, _, wall_def, wall_sel, lbl_font, lbl_fm = _shared_pens()
        p.setBrush(Qt.NoBrush)
        p.setPen(wall_sel if (self.isSelected() and not on_tv) else wall_def)
        p.drawRect(self._r_full)

        # GM-only Starting Zone highlight (high-contrast beacon halo + roof glow + zoom-resilient job pill; never shown to Players)
        sz_job = getattr(self, "start_zone_job", "")
        if sz_job and not on_tv:
            sz_col = QColor(getattr(self, "start_zone_color", "") or "#facc15")
            # 1. Soft outer halo glow so all 12 starting buildings pop out of dense town blocks
            halo_col = QColor(sz_col)
            halo_col.setAlpha(110)
            halo_pen = QPen(halo_col, 10.0)
            halo_pen.setCosmetic(True)
            p.setBrush(Qt.NoBrush)
            p.setPen(halo_pen)
            p.drawRect(self._r_full)

            # 2. Vivid roof wash + crisp outer colored border + bright gold-white inner accent
            tint = QColor(sz_col)
            tint.setAlpha(110)
            p.setPen(Qt.NoPen)
            p.setBrush(tint)
            p.drawRect(self._r_full)

            outer_pen = QPen(sz_col, 4.4)
            outer_pen.setCosmetic(True)
            p.setBrush(Qt.NoBrush)
            p.setPen(outer_pen)
            p.drawRect(self._r_full)

            inner_pen = QPen(QColor("#fef08a"), 1.8, Qt.DashLine)
            inner_pen.setCosmetic(True)
            p.setPen(inner_pen)
            p.drawRect(self._r_full)

            # 3. Zoom-resilient GM-only beacon/badge visible across ALL town zoom levels (0.015 .. 2.0+)
            if z >= 0.015:
                view_parent = widget.parent() if widget is not None else None
                if not getattr(view_parent, "_is_navigating", False):
                    p.save()
                    p.translate(w * 0.5, h * 0.5 if w * z < 34.0 else 0.0)
                    if abs(self.angle) > 1e-4:
                        p.rotate(-self.angle)
                    inv_z = 1.0 / z
                    p.scale(inv_z, inv_z)
                    if w * z < 26.0:
                        # Compact glowing star beacon at wide town-overview zoom
                        p.setBrush(sz_col)
                        p.setPen(QPen(QColor("#fef08a"), 1.8))
                        p.drawEllipse(QPointF(0.0, 0.0), 6.5, 6.5)
                        p.setPen(QColor("#0f172a"))
                        bf = QFont()
                        bf.setBold(True)
                        bf.setPixelSize(9)
                        p.setFont(bf)
                        p.drawText(QRectF(-7.0, -7.0, 14.0, 14.0), Qt.AlignCenter, "★")
                    else:
                        tag_font = QFont()
                        tag_font.setBold(True)
                        tag_font.setPixelSize(10)
                        p.setFont(tag_font)
                        tfm = QFontMetricsF(tag_font)
                        tag_txt = tfm.elidedText(f"★ {sz_job}", Qt.ElideRight, max(78.0, w * z))
                        tw = tfm.horizontalAdvance(tag_txt) + 12.0
                        tbox = QRectF(-tw * 0.5, -18.0 if w * z >= 34.0 else -8.0, tw, 16.0)
                        p.setBrush(QColor(15, 23, 42, 240))
                        p.setPen(QPen(sz_col, 1.6))
                        p.drawRoundedRect(tbox, 4.0, 4.0)
                        p.setPen(QColor("#fef08a"))
                        p.drawText(tbox, Qt.AlignCenter, tag_txt)
                    p.restore()

        # Building Status Stamp (Looted / Searched / Barricaded / Safehouse / Cleared — visible to GM & Players)
        st_tag = getattr(self, "status_tag", "")
        if st_tag and st_tag in BUILDING_STATUS_STYLES:
            st_col_hex, st_txt, st_fg_hex = BUILDING_STATUS_STYLES[st_tag]
            st_col = QColor(st_col_hex)
            if st_tag == "Looted":
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(15, 23, 42, 95))
                p.drawRect(self._r_full)
            elif st_tag in ("Safehouse", "Barricaded"):
                accent_pen = QPen(st_col, 3.0)
                accent_pen.setCosmetic(True)
                p.setBrush(Qt.NoBrush)
                p.setPen(accent_pen)
                p.drawRect(self._r_full)
            if w * z >= 28.0 and h * z >= 18.0:
                view_parent = widget.parent() if widget is not None else None
                if not getattr(view_parent, "_is_navigating", False):
                    p.save()
                    p.translate(w * 0.5, h)
                    if abs(self.angle) > 1e-4:
                        p.rotate(-self.angle)
                    inv_z = 1.0 / z
                    p.scale(inv_z, inv_z)
                    sf = QFont()
                    sf.setBold(True)
                    sf.setPixelSize(9)
                    p.setFont(sf)
                    sfm = QFontMetricsF(sf)
                    tw = sfm.horizontalAdvance(st_txt) + 10.0
                    sbox = QRectF(-tw * 0.5, -16.0, tw, 14.0)
                    p.setBrush(QColor(15, 23, 42, 232))
                    p.setPen(QPen(st_col, 1.3))
                    p.drawRoundedRect(sbox, 3.5, 3.5)
                    p.setPen(QColor(st_fg_hex))
                    p.drawText(sbox, Qt.AlignCenter, st_txt)
                    p.restore()

        if self._r_door is not None and w * z >= 18.0:
            p.setPen(Qt.NoPen)
            p.setBrush(_DOOR_NOTCH_BRUSH)
            p.drawRect(self._r_door)

        if self.label and min(w, h) * z > 24.0 and w * z > 36.0:
            # Skip label rasterization during active fast pan/zoom drags; restores immediately when settled!
            view_parent = widget.parent() if widget is not None else None
            if not getattr(view_parent, "_is_navigating", False):
                bucket = int(w * z / 6.0)
                ec = self._elided_cache
                if ec is None or ec[0] != bucket or ec[1] != self.label:
                    elided = lbl_fm.elidedText(self.label, Qt.ElideRight, w * z - 8.0)
                    self._elided_cache = (bucket, self.label, elided)
                else:
                    elided = ec[2]
                sw = max(w, h) * z
                p.save()
                p.translate(w * 0.5, h * 0.5)
                if abs(self.angle) > 1e-4:
                    p.rotate(-self.angle)
                inv_z = 1.0 / z
                p.scale(inv_z, inv_z)
                p.setFont(lbl_font)
                p.setPen(self._c_label_pen)
                p.drawText(QRectF(-sw * 0.5, -sw * 0.5, sw, sw), Qt.AlignCenter, elided)
                p.restore()


class TerrainItem(QGraphicsPathItem):
    def __init__(self, pts, terrain, mode="brush", width_ft=20):
        super().__init__()
        self.pts, self.terrain, self.mode = [QPointF(p) for p in pts], terrain, mode
        self.width_ft = width_ft
        self.floor = "1F"
        self.setZValue(-10)
        self.rebuild()

    def rebuild(self):
        path = QPainterPath()
        if self.pts:
            path.moveTo(self.pts[0])
            for p in self.pts[1:]:
                path.lineTo(p)
        self.setPath(path)
        color = QColor(TERRAIN[self.terrain])
        if self.mode == "rect":
            self.setPen(QPen(Qt.NoPen))
            self.setBrush(QBrush(color))
        else:
            self.setPen(QPen(color, self.width_ft * UNITS_PER_FT, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            self.setBrush(Qt.NoBrush)

    def add_point(self, p):
        self.pts.append(QPointF(p))
        path = self.path()
        path.lineTo(p)
        self.setPath(path)

    def to_dict(self):
        d = {"type": "terrain", "terrain": self.terrain, "mode": self.mode, "width_ft": self.width_ft,
             "x": self.pos().x(), "y": self.pos().y(), "pts": [[p.x(), p.y()] for p in self.pts]}
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d


class PropItem(QGraphicsItem):
    def __init__(self, kind, w, h, rot=0):
        super().__init__()
        self.kind, self.w, self.h, self.rot = kind, w, h, rot
        self.floor = "1F"
        self._brect = QRectF(-4, -4, w + 8, h + 8)
        self._r_dst = QRectF(0, 0, w, h)
        self.setFlags(ENV_FLAGS)
        self.setZValue(4)
        if rot:
            self.setTransformOriginPoint(w / 2, h / 2)
            self.setRotation(rot)

    def boundingRect(self):
        return self._brect

    def shape(self):
        p = QPainterPath()
        p.addRect(0, 0, self.w, self.h)
        return p

    def to_dict(self):
        d = {"type": "prop", "kind": self.kind, "w": self.w, "h": self.h, "rot": self.rot,
             "x": self.pos().x(), "y": self.pos().y()}
        if getattr(self, "floor", "1F") != "1F":
            d["floor"] = self.floor
        return d

    def paint(self, p, option, widget=None):
        on_tv = widget is not None and widget.property("player_view")
        cur_z = Zoom.tv if on_tv else Zoom.dm
        # Fast LOD cull before worldTransform/fog checks: props are sub-pixel below zoom 0.032
        if cur_z < 0.032:
            return
        if on_tv and hidden_in_fog(self):
            return
        wt = p.worldTransform()
        z = math.hypot(wt.m11(), wt.m12())
        # LOD cull sub-pixel tiny props when zoomed far out
        if max(self.w, self.h) * z < 3.5:
            return
        pm = get_prop_pixmap(self.kind)
        if pm is not None and not pm.isNull():
            p.drawPixmap(self._r_dst, pm, QRectF(pm.rect()))
        else:
            p.setBrush(QColor("#888888"))
            p.setPen(QPen(QColor("#222222"), 2))
            p.drawRect(self._r_dst)
        if self.isSelected() and not on_tv:
            sel_pen = _shared_pens()[0]
            p.setPen(sel_pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(self._r_dst)


class RevealItem(TerrainItem):
    _instances = weakref.WeakSet()

    def __init__(self, pts, mode="brush", width_ft=20):
        self._outline = QPainterPath()
        super().__init__(pts, "Grass", mode, width_ft)
        RevealItem._instances.add(self)
        self.setZValue(-8)

    def rebuild(self):
        super().rebuild()
        self.setBrush(Qt.NoBrush)
        self._outline = self.shape().simplified()

    def add_point(self, p):
        super().add_point(p)
        self._outline = self.shape().simplified()

    def area(self):
        return self._outline.translated(self.pos())

    def to_dict(self):
        d = super().to_dict()
        d["type"] = "reveal"
        return d

    def paint(self, p, option, widget=None):
        if widget is not None and widget.property("player_view"):
            return
        pen = QPen(QColor("#22d3ee"), 1.5, Qt.DashLine)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(QColor(34, 211, 238, 28))
        p.drawPath(self._outline)


class PlayerFrame(QGraphicsRectItem):
    def __init__(self, on_move):
        super().__init__(0, 0, 1000, 600)
        self.on_move = on_move
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(100)

    def margin(self):
        return 10 / max(Zoom.dm, 1e-9)

    def refresh(self):
        self.prepareGeometryChange()
        self.update()

    def set_view_rect(self, r):
        self.prepareGeometryChange()
        self.setRect(0, 0, r.width(), r.height())
        self.setPos(r.topLeft())

    def boundingRect(self):
        m = self.margin()
        return self.rect().adjusted(-m, -m, m, m)

    def shape(self):
        m = self.margin()
        outer, inner = QPainterPath(), QPainterPath()
        outer.addRect(self.rect().adjusted(-m, -m, m, m))
        inner.addRect(self.rect().adjusted(m, m, -m, -m))
        return outer.subtracted(inner)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.on_move()
        return super().itemChange(change, value)

    def paint(self, p, option, widget=None):
        if widget is not None and widget.property("player_view"):
            return
        r = self.rect()
        pen = QPen(QColor("#22d3ee"), 2.5, Qt.DashLine)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        hs = 6 / max(Zoom.dm, 1e-9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#22d3ee"))
        for cx, cy in ((r.left(), r.top()), (r.right(), r.top()), (r.left(), r.bottom()), (r.right(), r.bottom())):
            p.drawRect(QRectF(cx - hs, cy - hs, hs * 2, hs * 2))


def item_from_dict(d):
    t = d["type"]
    if t == "token":
        it = TokenItem(
            d["name"], d["initials"], d["color"], d["size"], d.get("player", False),
            d.get("vision_mod", 0), d.get("statuses", []), d.get("aura_ft", 0),
            d.get("aura_color", "#3b82f6"), d.get("image_path", ""),
            d.get("ruleset", ""), d.get("category", ""),
            d.get("profile_name", ""), d.get("profile", {}),
            d.get("light_ft", 0), d.get("light_cone", 360),
            d.get("facing", 0.0), d.get("light_color", "#fef08a"),
            d.get("altitude_ft", 0.0),
        )
    elif t == "building":
        it = BuildingItem(d["kind"], d["w"], d["h"], d.get("label", ""), d.get("interior_done", False),
                          d.get("zone", ""), d.get("angle", 0.0), d.get("height_ft", 0.0),
                          d.get("start_zone_job", ""), d.get("start_zone_color", ""),
                          d.get("status_tag", ""))
    elif t == "road":
        it = RoadItem([QPointF(x, y) for x, y in d["pts"]], d["style"],
                      d["width_ft"] if "width_ft" in d else d["width"] * 5)
    elif t == "fence":
        it = FenceItem([QPointF(x, y) for x, y in d["pts"]], d["style"], d.get("width") or 1,
                       hp_max=d.get("hp_max", 0), hp_cur=d.get("hp_cur"))
    elif t == "doorwall":
        it = DoorWallItem([QPointF(x, y) for x, y in d["pts"]], kind=d.get("kind", "door"),
                          is_open=d.get("is_open", False), is_door=d.get("is_door"),
                          hp_max=d.get("hp_max", 0), hp_cur=d.get("hp_cur"))
    elif t == "prop":
        it = PropItem(d["kind"], d["w"], d["h"], d.get("rot", 0))
    elif t == "hazard":
        it = HazardItem(d.get("kind", "fire"), d.get("size_sq"), d.get("label", ""), floor=d.get("floor", "1F"))
    elif t == "pin":
        it = PinItem(d.get("title", "Location Pin"), d.get("notes", ""), d.get("category", "Note"),
                     d.get("color"), d.get("visible_to_players", False), floor=d.get("floor", "1F"))
    elif t == "reveal":
        it = RevealItem([QPointF(x, y) for x, y in d["pts"]], d["mode"], d["width_ft"])
    elif t == "terrain":
        it = TerrainItem([QPointF(x, y) for x, y in d["pts"]], d["terrain"], d["mode"], d["width_ft"])
    elif t == "underlay":
        it = UnderlayItem(d["path"], d["w"], d["h"], d.get("opacity", 1.0))
    else:
        it = StrokeItem([QPointF(x, y) for x, y in d["pts"]], d["color"], d["width"], d.get("fill", False))
    if hasattr(it, "floor"):
        it.floor = d.get("floor", "1F") or "1F"
    it.setPos(d["x"], d["y"])
    return it

