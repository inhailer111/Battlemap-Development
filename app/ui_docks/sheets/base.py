import re
from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout, QMenu, QPushButton, QWidget,
)

ITEM_CONDITIONS = ["Pristine", "Worn", "Damaged", "Broken"]
CONDITION_COLORS = {
    "Pristine": "#22c55e",
    "Worn": "#eab308",
    "Damaged": "#f97316",
    "Broken": "#ef4444",
}
ITEM_PALETTE = [
    "#2563eb", "#0d9488", "#d97706", "#7c3aed",
    "#be123c", "#0284c7", "#4f46e5", "#15803d",
]


def parse_gear_item(text: str):
    """Parse 'Fire Axe (3x1)' -> ('Fire Axe', 3, 1)."""
    m = re.search(r"\((\d+)\s*[xX×]\s*(\d+)\)", text)
    if m:
        w = max(1, min(7, int(m.group(1))))
        h = max(1, min(7, int(m.group(2))))
        name = re.sub(r"\s*\(\d+\s*[xX×]\s*\d+\)", "", text).strip()
        return name or text.strip(), w, h
    return text.strip(), 1, 1


def find_free_slot(items: list, cols: int, rows: int, w: int, h: int, ignore_idx: int = -1):
    """Return (x, y) of first free cell region for a (w x h) item, or None."""
    w, h = max(1, min(cols, w)), max(1, min(rows, h))
    occ = [[False] * cols for _ in range(rows)]
    for i, it in enumerate(items):
        if i == ignore_idx:
            continue
        ix, iy = int(it.get("x", 0)), int(it.get("y", 0))
        iw, ih = max(1, int(it.get("w", 1))), max(1, int(it.get("h", 1)))
        for yy in range(max(0, iy), min(rows, iy + ih)):
            for xx in range(max(0, ix), min(cols, ix + iw)):
                occ[yy][xx] = True
    for y in range(0, rows - h + 1):
        for x in range(0, cols - w + 1):
            if all(not occ[yy][xx] for yy in range(y, y + h) for xx in range(x, x + w)):
                return x, y
    return None


def can_place(items: list, cols: int, rows: int, x: int, y: int, w: int, h: int, ignore_idx: int = -1) -> bool:
    if x < 0 or y < 0 or x + w > cols or y + h > rows:
        return False
    for i, it in enumerate(items):
        if i == ignore_idx:
            continue
        ix, iy = int(it.get("x", 0)), int(it.get("y", 0))
        iw, ih = max(1, int(it.get("w", 1))), max(1, int(it.get("h", 1)))
        if not (x + w <= ix or ix + iw <= x or y + h <= iy or iy + ih <= y):
            return False
    return True


def resolve_layout_key(ruleset_name: str, ruleset_profile: dict) -> str:
    schema = (ruleset_profile or {}).get("character_sheet", {})
    layout = schema.get("layout", "")
    if layout:
        return layout
    low = str(ruleset_name or "").lower()
    if "contagion" in low:
        return "contagion"
    if "5e" in low or "d&d" in low:
        return "dnd5e"
    if "one-page" in low or "opr" in low:
        return "opr"
    if "pathfinder" in low or "pf2" in low:
        return "pf2e"
    if "brp" in low or "d100" in low or "cthulhu" in low:
        return "brp"
    return "generic"


class GridInventoryWidget(QWidget):
    """Interactive spatial inventory grid (Contagion-style) with drag-to-move, right-click rotate/condition/delete."""
    changed = Signal()

    def __init__(self, grid_data: dict, cell_px: int = 34, parent=None):
        super().__init__(parent)
        self.grid_data = grid_data
        self.cell_px = cell_px
        self._drag_idx = -1
        self._drag_off = (0, 0)
        self._hover_cell = None
        self.setMouseTracking(True)
        self._sync_size()

    def set_grid_data(self, grid_data: dict):
        self.grid_data = grid_data
        self._drag_idx = -1
        self._sync_size()
        self.update()

    def _sync_size(self):
        cols = max(1, int(self.grid_data.get("cols", 7)))
        rows = max(1, int(self.grid_data.get("rows", 7)))
        self.setFixedSize(cols * self.cell_px + 2, rows * self.cell_px + 2)

    def _cell_at(self, pos):
        c = int(pos.x() // self.cell_px)
        r = int(pos.y() // self.cell_px)
        cols = max(1, int(self.grid_data.get("cols", 7)))
        rows = max(1, int(self.grid_data.get("rows", 7)))
        if 0 <= c < cols and 0 <= r < rows:
            return c, r
        return None

    def _item_at(self, c: int, r: int) -> int:
        items = self.grid_data.get("items", [])
        for i in range(len(items) - 1, -1, -1):
            it = items[i]
            ix, iy = int(it.get("x", 0)), int(it.get("y", 0))
            iw, ih = max(1, int(it.get("w", 1))), max(1, int(it.get("h", 1)))
            if ix <= c < ix + iw and iy <= r < iy + ih:
                return i
        return -1

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cols = max(1, int(self.grid_data.get("cols", 7)))
        rows = max(1, int(self.grid_data.get("rows", 7)))
        cs = self.cell_px

        p.fillRect(self.rect(), QColor("#111622"))
        p.setPen(QPen(QColor("#263043"), 1))
        for r in range(rows):
            for c in range(cols):
                p.drawRect(c * cs + 1, r * cs + 1, cs, cs)

        items = self.grid_data.get("items", [])
        if 0 <= self._drag_idx < len(items) and self._hover_cell is not None:
            it = items[self._drag_idx]
            iw, ih = max(1, int(it.get("w", 1))), max(1, int(it.get("h", 1)))
            tx = self._hover_cell[0] - self._drag_off[0]
            ty = self._hover_cell[1] - self._drag_off[1]
            ok = can_place(items, cols, rows, tx, ty, iw, ih, ignore_idx=self._drag_idx)
            p.setPen(QPen(QColor("#22c55e" if ok else "#ef4444"), 2))
            p.setBrush(QColor(34, 197, 94, 55) if ok else QColor(239, 68, 68, 55))
            p.drawRoundedRect(QRectF(tx * cs + 3, ty * cs + 3, iw * cs - 4, ih * cs - 4), 4, 4)

        font = QFont()
        font.setPixelSize(10)
        font.setBold(True)
        p.setFont(font)
        for idx, it in enumerate(items):
            ix, iy = int(it.get("x", 0)), int(it.get("y", 0))
            iw, ih = max(1, int(it.get("w", 1))), max(1, int(it.get("h", 1)))
            rect = QRectF(ix * cs + 3, iy * cs + 3, iw * cs - 4, ih * cs - 4)
            base_col = QColor(it.get("color", "#2563eb"))
            base_col.setAlpha(140 if idx == self._drag_idx else 215)
            p.setBrush(base_col)
            p.setPen(QPen(QColor("#e2e8f0"), 1.2))
            p.drawRoundedRect(rect, 5, 5)

            cond = it.get("condition", "Worn")
            p.setBrush(QColor(CONDITION_COLORS.get(cond, "#eab308")))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(rect.right() - 8, rect.top() + 3, 5, 5))

            p.setPen(QColor("#ffffff"))
            p.drawText(rect.adjusted(3, 2, -6, -2), Qt.AlignCenter | Qt.TextWordWrap, str(it.get("name", "Item")))
        p.end()

    def mousePressEvent(self, e):
        cell = self._cell_at(e.position())
        if cell is None:
            return
        idx = self._item_at(*cell)
        if e.button() == Qt.LeftButton and idx >= 0:
            it = self.grid_data["items"][idx]
            self._drag_idx = idx
            self._drag_off = (cell[0] - int(it.get("x", 0)), cell[1] - int(it.get("y", 0)))
            self._hover_cell = cell
            self.update()
        elif e.button() == Qt.RightButton and idx >= 0:
            self._show_item_menu(idx, e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._drag_idx >= 0:
            self._hover_cell = self._cell_at(e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._drag_idx >= 0:
            items = self.grid_data.get("items", [])
            if self._drag_idx < len(items) and self._hover_cell is not None:
                it = items[self._drag_idx]
                cols = max(1, int(self.grid_data.get("cols", 7)))
                rows = max(1, int(self.grid_data.get("rows", 7)))
                iw, ih = max(1, int(it.get("w", 1))), max(1, int(it.get("h", 1)))
                tx = self._hover_cell[0] - self._drag_off[0]
                ty = self._hover_cell[1] - self._drag_off[1]
                if can_place(items, cols, rows, tx, ty, iw, ih, ignore_idx=self._drag_idx):
                    it["x"], it["y"] = tx, ty
                    self.changed.emit()
            self._drag_idx = -1
            self._hover_cell = None
            self.update()

    def _show_item_menu(self, idx: int, gpos):
        items = self.grid_data.get("items", [])
        if not (0 <= idx < len(items)):
            return
        it = items[idx]
        cols = max(1, int(self.grid_data.get("cols", 7)))
        rows = max(1, int(self.grid_data.get("rows", 7)))
        menu = QMenu(self)
        menu.addAction(f"{it.get('name', 'Item')} ({it.get('w', 1)}x{it.get('h', 1)} · {it.get('condition', 'Worn')})").setEnabled(False)
        menu.addSeparator()

        def _rotate():
            nw, nh = int(it.get("h", 1)), int(it.get("w", 1))
            ix, iy = int(it.get("x", 0)), int(it.get("y", 0))
            if can_place(items, cols, rows, ix, iy, nw, nh, ignore_idx=idx):
                it["w"], it["h"] = nw, nh
            else:
                pos = find_free_slot(items, cols, rows, nw, nh, ignore_idx=idx)
                if pos is not None:
                    it["x"], it["y"], it["w"], it["h"] = pos[0], pos[1], nw, nh
            self.update()
            self.changed.emit()

        def _set_cond(c):
            it["condition"] = c
            self.update()
            self.changed.emit()

        def _remove():
            items.pop(idx)
            self.update()
            self.changed.emit()

        menu.addAction("Rotate 90°", _rotate)
        csub = menu.addMenu("Condition")
        for c in ITEM_CONDITIONS:
            act = csub.addAction(c, lambda _=False, cc=c: _set_cond(cc))
            act.setCheckable(True)
            act.setChecked(it.get("condition", "Worn") == c)
        menu.addSeparator()
        menu.addAction("Remove Item", _remove)
        menu.exec(gpos)


class BoxTrackWidget(QWidget):
    """Row of clickable numbered/labeled boxes (Infection Clock, Exhaustion, Death Saves, Hero Points)."""
    valueChanged = Signal(int)

    def __init__(self, count: int, value: int = 0, active_color: str = "#ef4444", labels=None, parent=None):
        super().__init__(parent)
        self.count = count
        self.value = value
        self.active_color = active_color
        self.labels = labels or [str(i + 1) for i in range(count)]
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.btns = []
        for i in range(count):
            b = QPushButton(self.labels[i])
            b.setFixedHeight(23)
            b.setMinimumWidth(22)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, idx=i: self._toggle(idx))
            lay.addWidget(b)
            self.btns.append(b)
        self._refresh()

    def _toggle(self, idx: int):
        new_val = idx if self.value == idx + 1 else idx + 1
        self.set_value(new_val)
        self.valueChanged.emit(self.value)

    def set_value(self, val: int):
        self.value = max(0, min(self.count, int(val)))
        self._refresh()

    def _refresh(self):
        for i, b in enumerate(self.btns):
            if i < self.value:
                b.setStyleSheet(
                    f"QPushButton {{ background:{self.active_color}; color:#ffffff; border:1px solid #f8fafc; "
                    f"border-radius:4px; font-weight:bold; font-size:11px; padding:1px 4px; }}"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background:#1e293b; color:#94a3b8; border:1px solid #334155; "
                    "border-radius:4px; font-size:11px; padding:1px 4px; }"
                    "QPushButton:hover { border-color:#60a5fa; color:#e2e8f0; }"
                )
