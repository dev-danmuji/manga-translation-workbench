#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import uuid
from collections import OrderedDict
from datetime import datetime
from typing import Dict, List, Optional, Tuple

if sys.platform.startswith("linux"):
    if not os.environ.get("QT_IM_MODULE"):
        _im = ""
        _xmod = os.environ.get("XMODIFIERS", "").lower()
        if "fcitx" in _xmod:
            _im = "fcitx"
        elif "ibus" in _xmod:
            _im = "ibus"
        else:
            try:
                import subprocess
                _out = subprocess.check_output(["ps", "-e"], text=True).lower()
                if "fcitx" in _out:
                    _im = "fcitx"
                elif "ibus" in _out:
                    _im = "ibus"
            except Exception:
                pass
        if _im:
            # Forcing XIM fallback since pip PySide6 usually lacks matching Qt6 fcitx plugins
            os.environ["QT_IM_MODULE"] = "xim"
            os.environ["XMODIFIERS"] = f"@im={_im}"
            os.environ["GTK_IM_MODULE"] = _im

    # Fallback to xcb if Wayland fcitx5 is buggy
    if not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"


from PySide6.QtCore import (
    QAbstractListModel,
    QByteArray,
    QDataStream,
    QEvent,
    QIODevice,
    QModelIndex,
    QItemSelectionModel,
    QMimeData,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QCursor, QDrag, QFont, QKeySequence, QPainter, QPen, QPixmap, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QFormLayout,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QListView,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStyledItemDelegate,
    QScrollArea,
    QSplitter,
    QStyle,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


ALLOWED_ACTIONS = {
    "autosave",
    "manual_save",
    "navigate_next",
    "navigate_prev",
    "close_flush",
}
STATE_FIELDS = (
    "source",
    "target",
    "annotation",
    "reading_order_hint",
)
DEFAULT_PAGE_CACHE_LIMIT = 2
DEFAULT_CROP_CACHE_LIMIT = 12
DEFAULT_PAGE_CACHE_MB = 192
DEFAULT_CROP_CACHE_MB = 96
DEFAULT_MARKDOWN_FILENAME = "review_output.md"
DEFAULT_MARKDOWN_BLOCKS_FILENAME = "markdown_blocks.json"
DEFAULT_WORK_DIRNAME = "work"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _env_int(name: str, default: int, min_value: int = 1, max_value: int = 512) -> int:
    raw = os.getenv(name, "")
    try:
        value = int(raw)
    except Exception:
        value = default
    return max(min_value, min(max_value, value))


def load_json(path: str) -> Dict:
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def save_json(path: str, data: Dict) -> None:
    dir_path = os.path.dirname(path)
    if dir_path:
        os.makedirs(dir_path, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


# Reused from margin__descent_editor_pyqt.py
def make_uuid() -> str:
    return uuid.uuid4().hex


def normalize_reading_order_hint(value, fallback: int) -> int:
    try:
        v = int(value)
    except Exception:
        v = int(fallback)
    return max(1, v)


def editable_payload_from_item(item: Dict) -> Dict:
    fallback_hint = normalize_reading_order_hint(item.get("item_index", 0), int(item.get("item_index", 0)) + 1)
    payload = {
        "source": str(item.get("source", item.get("jp_transcript", item.get("mangaocr_raw", "")))),
        "target": str(item.get("target", item.get("kr_corpus", ""))),
        "annotation": str(item.get("annotation", "")),
        "reading_order_hint": normalize_reading_order_hint(item.get("reading_order_hint", fallback_hint), fallback_hint),
        "updated_at": str(item.get("updated_at", "") or now_iso()),
    }
    return payload


def payload_signature(payload: Dict) -> Tuple:
    return (
        str(payload.get("source", "")),
        str(payload.get("target", "")),
        str(payload.get("annotation", "")),
    )


def rebuild_latest_from_records(records_path: str) -> Dict:
    items: Dict[str, Dict] = {}
    current_item_uuid = ""
    updated_at = now_iso()
    if not os.path.isfile(records_path):
        return {"version": 1, "updated_at": updated_at, "current_item_uuid": "", "items": {}}

    try:
        with open(records_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if not isinstance(rec, dict):
                    continue
                item_uuid = str(rec.get("item_uuid", "")).strip()
                payload = rec.get("payload", {})
                if not item_uuid or not isinstance(payload, dict):
                    continue
                row = {
                    "source": str(payload.get("source", payload.get("jp_transcript", payload.get("mangaocr_raw", "")))),
                    "target": str(payload.get("target", payload.get("kr_corpus", ""))),
                    "annotation": str(payload.get("annotation", "")),
                    "reading_order_hint": normalize_reading_order_hint(
                        payload.get("reading_order_hint", rec.get("item_index", 0) + 1),
                        int(rec.get("item_index", 0)) + 1,
                    ),
                    "updated_at": str(payload.get("updated_at", "") or str(rec.get("timestamp", "")) or now_iso()),
                }
                items[item_uuid] = row  # last-write-wins
                current_item_uuid = item_uuid
                updated_at = str(rec.get("timestamp", "")) or updated_at
    except Exception:
        pass

    return {
        "version": 1,
        "updated_at": updated_at,
        "current_item_uuid": current_item_uuid,
        "items": items,
    }


def event_pos_to_qpoint(event) -> QPoint:
    position_fn = getattr(event, "position", None)
    if callable(position_fn):
        try:
            pos = position_fn()
            if isinstance(pos, QPointF):
                return pos.toPoint()
            if isinstance(pos, QPoint):
                return pos
        except Exception:
            pass
    pos_fn = getattr(event, "pos", None)
    if callable(pos_fn):
        try:
            pos = pos_fn()
            if isinstance(pos, QPointF):
                return pos.toPoint()
            if isinstance(pos, QPoint):
                return pos
        except Exception:
            pass
    return QPoint()


def qbytearray_to_b64_text(value: QByteArray) -> str:
    try:
        return bytes(value.toBase64()).decode("ascii")
    except Exception:
        return ""


def qbytearray_from_b64_text(text: str) -> QByteArray:
    raw = str(text or "").strip()
    if not raw:
        return QByteArray()
    try:
        return QByteArray.fromBase64(raw.encode("ascii"))
    except Exception:
        return QByteArray()


def markdown_line_from_block(block: Dict) -> str:
    source = str(block.get("source", "custom"))
    kind = str(block.get("kind", "paragraph"))
    if source == "auto_header":
        return str(block.get("line", "")).rstrip()
    if source == "auto_item":
        item_uuid = str(block.get("item_uuid", "")).strip()
        text_body = str(block.get("text", ""))
        return f"- [uuid:{item_uuid}] {text_body}".rstrip()

    text = str(block.get("text", "")).rstrip()
    if kind == "heading":
        if text.startswith("#"):
            return text
        return f"## {text}".rstrip()
    if kind == "bullet":
        if text.startswith("- "):
            return text
        return f"- {text}".rstrip()
    return text


def block_edit_text(block: Dict) -> str:
    source = str(block.get("source", ""))
    if source in {"auto_item", "custom"}:
        return str(block.get("text", ""))
    return markdown_line_from_block(block)


def blocks_effectively_equal(a: Dict, b: Dict) -> bool:
    # Shared equality contract for both sync-path and model-path.
    # A block is considered same only when id/source/kind + display/edit text match.
    return (
        str(a.get("id", "")) == str(b.get("id", ""))
        and str(a.get("source", "")) == str(b.get("source", ""))
        and str(a.get("kind", "")) == str(b.get("kind", ""))
        and markdown_line_from_block(a) == markdown_line_from_block(b)
        and block_edit_text(a) == block_edit_text(b)
    )


class MarkdownBlockModel(QAbstractListModel):
    BlockRole = Qt.UserRole + 1

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.blocks: List[Dict] = []
        self.on_block_edited = None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.blocks)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self.blocks):
            return None
        block = self.blocks[row]
        if role == Qt.DisplayRole:
            return markdown_line_from_block(block)
        if role == Qt.EditRole:
            return block_edit_text(block)
        if role == self.BlockRole:
            return block
        if role == Qt.ToolTipRole:
            return markdown_line_from_block(block)
        return None

    def supportedDropActions(self) -> Qt.DropActions:
        return Qt.MoveAction

    def mimeTypes(self) -> List[str]:
        return ["application/x-markdown-block-row"]

    def mimeData(self, indexes: List[QModelIndex]) -> QMimeData:
        mime_data = QMimeData()
        rows = []
        for index in indexes:
            if index.isValid():
                rows.append(index.row())
        payload = json.dumps(rows, ensure_ascii=True).encode("utf-8")
        mime_data.setData("application/x-markdown-block-row", QByteArray(payload))
        return mime_data

    def dropMimeData(self, data: QMimeData, action: Qt.DropAction, row: int, column: int, parent: QModelIndex) -> bool:
        if action == Qt.IgnoreAction:
            return True
        if not data.hasFormat("application/x-markdown-block-row"):
            return False

        try:
            encoded_data = bytes(data.data("application/x-markdown-block-row"))
            rows = json.loads(encoded_data.decode("utf-8"))
            if not isinstance(rows, list):
                return False
            rows = [int(r) for r in rows]
        except Exception:
            return False

        if not rows:
            return False

        # Only support moving one row at a time for simplicity
        src_row = rows[0]

        if row == -1:  # Dropped on nothing, append to end
            dst_row = len(self.blocks)
        else:
            dst_row = row

        # Adjust destination row if moving from above
        if src_row < dst_row:
            dst_row -= 1

        return self.move_row_block(src_row, dst_row)


    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemIsEnabled
        block = self.blocks[index.row()]
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if str(block.get("source", "")) in {"auto_item", "custom"}:
            flags |= Qt.ItemIsEditable
        if str(block.get("source", "")) == "custom":
            flags |= Qt.ItemIsDragEnabled
        return flags

    def setData(self, index: QModelIndex, value, role: int = Qt.EditRole) -> bool:
        if role != Qt.EditRole or not index.isValid() or not (0 <= index.row() < len(self.blocks)):
            return False
        block = dict(self.blocks[index.row()])
        source = str(block.get("source", ""))
        if source not in {"auto_item", "custom"}:
            return False
        block["text"] = str(value or "")
        self.blocks[index.row()] = block
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole, self.BlockRole])
        if callable(self.on_block_edited):
            self.on_block_edited(index.row(), block)
        return True

    def set_blocks_reset(self, blocks: List[Dict]) -> None:
        self.beginResetModel()
        self.blocks = list(blocks)
        self.endResetModel()

    def update_row_block(self, row: int, block: Dict) -> None:
        if not (0 <= row < len(self.blocks)):
            return
        old_block = self.blocks[row]
        if blocks_effectively_equal(old_block, block):
            return
        self.blocks[row] = block
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx, [Qt.DisplayRole, Qt.EditRole, self.BlockRole])

    def insert_row_block(self, row: int, block: Dict) -> int:
        row = max(0, min(row, len(self.blocks)))
        self.beginInsertRows(QModelIndex(), row, row)
        self.blocks.insert(row, block)
        self.endInsertRows()
        return row

    def remove_row_block(self, row: int) -> bool:
        if not (0 <= row < len(self.blocks)):
            return False
        self.beginRemoveRows(QModelIndex(), row, row)
        self.blocks.pop(row)
        self.endRemoveRows()
        return True

    def move_row_block(self, src: int, dst: int) -> bool:
        if not (0 <= src < len(self.blocks)) or not (0 <= dst < len(self.blocks)):
            return False
        if src == dst:
            return False
        destination_child = dst + 1 if src < dst else dst
        if not self.beginMoveRows(QModelIndex(), src, src, QModelIndex(), destination_child):
            return False
        block = self.blocks.pop(src)
        self.blocks.insert(dst, block)
        self.endMoveRows()
        return True


class MarkdownBlockDelegate(QStyledItemDelegate):
    CONTROL_W = 48
    _FONT_HANDLE = QFont()
    _FONT_HANDLE.setPointSize(14)
    _FONT_TEXT = QFont()
    _FONT_TEXT.setPointSize(10)
    _FONT_TEXT.setBold(False)

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        painter.save()
        rect = option.rect
        selected = bool(option.state & QStyle.State_Selected) if hasattr(option, "state") else False
        block = index.data(MarkdownBlockModel.BlockRole) or {}
        source = str(block.get("source", ""))
        if selected:
            painter.fillRect(rect, QColor(59, 130, 246, 26))

        # Bottom separator
        painter.setPen(QColor("#d1d5db")) # light gray
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        controls_rect = QRectF(float(rect.x()), float(rect.y()), float(self.CONTROL_W), float(rect.height()))
        text_rect = QRectF(float(rect.x() + self.CONTROL_W + 4), float(rect.y()), float(rect.width() - self.CONTROL_W - 8), float(rect.height()))

        # Keep left control gutter minimal; reordering is handled from context menu.
        painter.setFont(self._FONT_HANDLE)
        painter.setPen(QColor("#cbd5e1"))
        painter.drawText(controls_rect.adjusted(8.0, 0.0, 0.0, 0.0), int(Qt.AlignVCenter | Qt.AlignLeft), "·")
        
        painter.setPen(QColor("#000000"))
        text = str(index.data(Qt.DisplayRole) or "")
        lines = text.split("\n", 1)
        if len(lines) == 2:
            hdr_rect = QRectF(text_rect.x(), text_rect.y(), text_rect.width(), text_rect.height() * 0.35)
            body_rect = QRectF(text_rect.x(), text_rect.y() + hdr_rect.height(), text_rect.width(), text_rect.height() * 0.65)
            hdr_font = QFont(self._FONT_TEXT)
            hdr_font.setBold(True)
            painter.setFont(hdr_font)
            painter.setPen(QColor("#374151"))
            painter.drawText(hdr_rect, int(Qt.AlignVCenter | Qt.AlignLeft), lines[0])
            painter.setFont(self._FONT_TEXT)
            painter.setPen(QColor("#000000"))
            painter.drawText(body_rect, int(Qt.AlignVCenter | Qt.AlignLeft | Qt.TextWordWrap), lines[1])
        else:
            painter.drawText(text_rect, int(Qt.AlignVCenter | Qt.AlignLeft | Qt.TextWordWrap), text)

        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        text = str(index.data(Qt.DisplayRole) or "")
        w = max(100, option.rect.width() - self.CONTROL_W - 8)
        lines = text.split("\n", 1)
        if len(lines) == 2:
            hdr_h = option.fontMetrics.height() + 4
            body_rect = option.fontMetrics.boundingRect(0, 0, w, 9999, int(Qt.AlignLeft | Qt.TextWordWrap), lines[1])
            h = max(48, hdr_h + body_rect.height() + 14)
        else:
            rect = option.fontMetrics.boundingRect(0, 0, w, 9999, int(Qt.AlignLeft | Qt.TextWordWrap), text)
            h = max(28, rect.height() + 12)
        return QSize(option.rect.width(), h)

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if isinstance(editor, QWidget):
            editor.setAttribute(Qt.WA_InputMethodEnabled, True)
            if hasattr(editor, "setObjectName"):
                editor.setObjectName("markdown_inline_editor")
        return editor


class MarkdownBlockListView(QListView):
    CONTROL_PLUS_W = 0
    CONTROL_HANDLE_W = 24

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.on_add_block = None
        self.on_open_menu = None
        self.on_move_block = None
        self.on_delete_row = None
        self._drag_row: Optional[int] = None
        self._drag_start = QPoint()
        self._drag_in_progress = False
        self._drop_indicator_row: Optional[int] = None
        self._drop_indicator_after = False
        self._drop_indicator_rect: Optional[QRect] = None
        self.setMouseTracking(True)
        self.setEditTriggers(QListView.DoubleClicked | QListView.EditKeyPressed)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setSelectionBehavior(QListView.SelectRows)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setUniformItemSizes(False)
        self.setWordWrap(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setDropIndicatorShown(False)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)


    def _row_from_pos(self, pos: QPoint) -> int:
        model = self.model()
        if model is None:
            return -1
        count = model.rowCount()
        if count <= 0:
            return -1

        index = self.indexAt(pos)
        if index.isValid():
            return index.row()

        first_rect = self.visualRect(model.index(0, 0))
        last_rect = self.visualRect(model.index(count - 1, 0))
        if first_rect.isValid() and pos.y() < first_rect.top():
            return 0
        if last_rect.isValid() and pos.y() > last_rect.bottom():
            return count

        nearest_row = -1
        nearest_dist = 10 ** 9
        for row in range(count):
            rect = self.visualRect(model.index(row, 0))
            if not rect.isValid():
                continue
            dist = abs(pos.y() - rect.center().y())
            if dist < nearest_dist:
                nearest_dist = dist
                nearest_row = row
        if nearest_row >= 0:
            return nearest_row
        return -1

    def _x_in_row(self, pos: QPoint, row: int) -> int:
        if row < 0:
            return -1
        rect = self.visualRect(self.model().index(row, 0))
        return pos.x() - rect.x()

    def _is_reorderable_row(self, row: int) -> bool:
        model = self.model()
        if model is None or not hasattr(model, "blocks"):
            return False
        return 0 <= row < len(model.blocks)

    def _last_reorderable_row(self) -> int:
        model = self.model()
        if model is None or not hasattr(model, "blocks"):
            return -1
        for row in range(len(model.blocks) - 1, -1, -1):
            if self._is_reorderable_row(row):
                return row
        return -1

    def _first_reorderable_row(self) -> int:
        model = self.model()
        if model is None or not hasattr(model, "blocks"):
            return -1
        for row in range(len(model.blocks)):
            if self._is_reorderable_row(row):
                return row
        return -1

    def _is_valid_drop_gap(self, gap: int) -> bool:
        model = self.model()
        if model is None:
            return False
        count = model.rowCount()
        if gap < 0 or gap > count:
            return False

        last_custom = self._last_reorderable_row()
        first_custom = self._first_reorderable_row()
        if last_custom < 0:
            return False
        # Allow top insertion only when the very first row is reorderable custom
        # so we still disallow auto/custom boundary gaps.
        if gap == 0 and first_custom == 0:
            return True
        if gap == (last_custom + 1):
            return True
        if 0 < gap < count and self._is_reorderable_row(gap - 1) and self._is_reorderable_row(gap):
            return True
        return False

    def _indicator_rect_for_gap(self, gap: int) -> Optional[QRect]:
        model = self.model()
        if model is None:
            return None
        count = model.rowCount()
        if count <= 0:
            return None

        if gap <= 0:
            y = self.visualRect(model.index(0, 0)).top()
        elif gap >= count:
            y = self.visualRect(model.index(count - 1, 0)).bottom()
        else:
            y = self.visualRect(model.index(gap, 0)).top()
        return QRect(0, max(0, y - 1), self.viewport().width(), 3)

    def _set_drop_indicator(self, row: Optional[int], after: bool, rect: Optional[QRect]) -> None:
        changed = (
            row != self._drop_indicator_row
            or after != self._drop_indicator_after
            or rect != self._drop_indicator_rect
        )
        self._drop_indicator_row = row
        self._drop_indicator_after = after
        self._drop_indicator_rect = rect
        if changed:
            self.viewport().update()

    def _clear_drop_indicator(self) -> None:
        self._set_drop_indicator(None, False, None)

    def _clear_drag_state(self) -> None:
        self._drag_row = None
        self._drag_start = QPoint()
        self._drag_in_progress = False
        self.unsetCursor()

    def _is_internal_drag(self, event) -> bool:
        src_obj = event.source()
        return src_obj is self or src_obj is self.viewport()

    def _is_valid_drag_event(self, event) -> bool:
        has_internal_source = self._is_internal_drag(event)
        has_internal_mime = bool(event.mimeData().hasFormat("application/x-markdown-block-row"))
        return (
            (has_internal_source or (self._drag_in_progress and has_internal_mime))
            and self._drag_row is not None
            and self._is_reorderable_row(self._drag_row)
        )

    def _compute_indicator_from_pos(self, pos: QPoint) -> Tuple[Optional[int], bool, Optional[QRect]]:
        model = self.model()
        if model is None or model.rowCount() <= 0:
            return None, False, None

        hover_row = self._row_from_pos(pos)
        row_count = model.rowCount()
        if hover_row < 0:
            return None, False, None

        indicator_row = hover_row
        indicator_after = False
        if hover_row >= row_count:
            indicator_row = row_count - 1
            indicator_after = True
        else:
            rect = self.visualRect(model.index(hover_row, 0))
            if not rect.isValid():
                return None, False, None
            indicator_after = pos.y() >= rect.center().y()

        gap = indicator_row + (1 if indicator_after else 0)
        if not self._is_valid_drop_gap(gap):
            return None, False, None

        indicator_rect = self._indicator_rect_for_gap(gap)
        if indicator_rect is None:
            return None, False, None

        return indicator_row, indicator_after, indicator_rect

    def mousePressEvent(self, event) -> None:
        pos = event_pos_to_qpoint(event)
        row = self._row_from_pos(pos)
        model = self.model()
        if row >= 0 and model is not None and row < model.rowCount() and event.button() == Qt.LeftButton:
            row_rect = self.visualRect(model.index(row, 0))
            if not row_rect.isValid() or not row_rect.contains(pos):
                super().mousePressEvent(event)
                return
            xrel = self._x_in_row(pos, row)

            # Drag handle path is intentionally disabled.
            if self.CONTROL_PLUS_W <= xrel < (self.CONTROL_PLUS_W + self.CONTROL_HANDLE_W):
                self._clear_drag_state()

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_row is not None and (event.buttons() & Qt.LeftButton):
            pos = event_pos_to_qpoint(event)
            if (pos - self._drag_start).manhattanLength() >= max(4, QApplication.startDragDistance()):
                self.startDrag(Qt.MoveAction)
            event.accept()
            return

        if self._drag_row is None and not (event.buttons() & Qt.LeftButton):
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_row is not None and not self._drag_in_progress and self.state() != QAbstractItemView.DraggingState:
            self._clear_drag_state()
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:
        if self._is_valid_drag_event(event):
            event.setDropAction(Qt.MoveAction)
            event.accept()
            return
        self._clear_drop_indicator()
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        if not self._is_valid_drag_event(event):
            self._clear_drop_indicator()
            event.ignore()
            return

        pos = event_pos_to_qpoint(event)
        indicator_row, indicator_after, rect = self._compute_indicator_from_pos(pos)
        if indicator_row is None or rect is None:
            self._clear_drop_indicator()
            event.ignore()
            return

        self._set_drop_indicator(indicator_row, indicator_after, rect)
        event.setDropAction(Qt.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event) -> None:
        self._clear_drop_indicator()
        event.accept()

    def dropEvent(self, event) -> None:
        moved = False
        model = self.model()
        src = self._drag_row if self._drag_row is not None else -1

        if (
            self._is_valid_drag_event(event)
            and model is not None
            and 0 <= src < model.rowCount()
            and self._is_reorderable_row(src)
        ):
            indicator_row = self._drop_indicator_row
            indicator_after = self._drop_indicator_after
            if indicator_row is None:
                indicator_row, indicator_after, rect = self._compute_indicator_from_pos(event_pos_to_qpoint(event))
                if indicator_row is not None and rect is not None:
                    self._set_drop_indicator(indicator_row, indicator_after, rect)

            if indicator_row is not None:
                gap = indicator_row + (1 if indicator_after else 0)
                dst = gap if gap <= src else gap - 1
                if 0 <= dst < model.rowCount() and dst != src and callable(self.on_move_block):
                    moved = bool(self.on_move_block(src, dst))

        self._clear_drop_indicator()
        self._clear_drag_state()

        if moved:
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def startDrag(self, supportedActions: Qt.DropActions) -> None:
        model = self.model()
        if model is None or self._drag_row is None:
            return
        if not (0 <= self._drag_row < model.rowCount()):
            return
        if not self._is_reorderable_row(self._drag_row):
            return

        index = model.index(self._drag_row, 0)
        mime_data = model.mimeData([index])
        if not mime_data:
            return

        drag = QDrag(self)
        drag.setMimeData(mime_data)
        drag.setPixmap(self.grab(self.visualRect(index)))
        drag.setHotSpot(self.mapFromGlobal(QCursor.pos()) - self.visualRect(index).topLeft())

        self._drag_in_progress = True
        self._clear_drop_indicator()
        drag.exec(supportedActions, Qt.MoveAction)
        self._drag_in_progress = False
        self._clear_drop_indicator()
        self._clear_drag_state()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._drop_indicator_rect is None:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.fillRect(self._drop_indicator_rect, QColor("#3b82f6"))
        painter.end()


    def contextMenuEvent(self, event) -> None:
        row = self._row_from_pos(event.pos())
        model = self.model()
        if row >= 0 and model is not None and row < model.rowCount() and callable(self.on_open_menu):
            row_rect = self.visualRect(model.index(row, 0))
            if row_rect.isValid() and row_rect.contains(event.pos()):
                self.on_open_menu(row, event.globalPos())
                event.accept()
                return
        super().contextMenuEvent(event)

    def _move_current_row_by_step(self, step: int) -> bool:
        if step not in (-1, 1):
            return False
        model = self.model()
        if model is None or model.rowCount() <= 0:
            return False
        row_count = model.rowCount()
        if row_count < 2:
            return False

        idx = self.currentIndex()
        current_row = idx.row() if idx.isValid() else -1
        src = current_row if 0 <= current_row < row_count else (0 if step > 0 else row_count - 1)
        dst = src + step
        if not (0 <= dst < row_count):
            return False

        if not callable(self.on_move_block):
            return False
        moved = bool(self.on_move_block(src, dst))
        if not moved:
            return False
        next_idx = model.index(dst, 0)
        self.setCurrentIndex(next_idx)
        if self.selectionModel() is not None:
            self.selectionModel().setCurrentIndex(next_idx, QItemSelectionModel.ClearAndSelect)
        self.scrollTo(next_idx, QAbstractItemView.PositionAtCenter)
        return True

    def keyPressEvent(self, event) -> None:
        focused = QApplication.focusWidget()
        inline_editor_active = self.state() == QListView.EditingState
        if not inline_editor_active and focused is not None and self.isAncestorOf(focused):
            inline_editor_active = isinstance(focused, (QLineEdit, QTextEdit, QPlainTextEdit))
        if inline_editor_active:
            super().keyPressEvent(event)
            return

        mods = event.modifiers()
        if mods & Qt.ShiftModifier:
            key = event.key()
            if key in (Qt.Key_Up, Qt.Key_8) and (key != Qt.Key_8 or (mods & Qt.KeypadModifier)):
                if self._move_current_row_by_step(-1):
                    event.accept()
                    return
            elif key in (Qt.Key_Down, Qt.Key_2) and (key != Qt.Key_2 or (mods & Qt.KeypadModifier)):
                if self._move_current_row_by_step(1):
                    event.accept()
                    return

        if event.key() == Qt.Key_Delete:
            idx = self.currentIndex()
            row = idx.row() if idx.isValid() else -1
            if row >= 0 and callable(self.on_delete_row):
                deleted = bool(self.on_delete_row(row))
                if deleted:
                    event.accept()
                    return
        super().keyPressEvent(event)


class PageView(QGraphicsView):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.scene_obj = QGraphicsScene(self)
        self.setScene(self.scene_obj)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.BoundingRectViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.image_item = QGraphicsPixmapItem()
        self.scene_obj.addItem(self.image_item)
        self._overlay_items: List[Tuple[QGraphicsRectItem, QGraphicsSimpleTextItem]] = []
        self._overlay_hit_regions: List[Tuple[QRectF, str, float]] = []
        self._current_uuid = ""
        self.on_layer_item_clicked = None

    def set_page_pixmap(self, pixmap: QPixmap) -> None:
        self.image_item.setPixmap(pixmap)
        self.scene_obj.setSceneRect(QRectF(pixmap.rect()))

    def _clear_overlays(self) -> None:
        for rect_item, text_item in self._overlay_items:
            self.scene_obj.removeItem(rect_item)
            self.scene_obj.removeItem(text_item)
        self._overlay_items.clear()
        self._overlay_hit_regions.clear()

    def _style_overlay(self, rect_item: QGraphicsRectItem, text_item: QGraphicsSimpleTextItem, item_type: str, selected: bool) -> None:
        if item_type == "sfx":
            edge = QColor(249, 115, 22)  # orange
            fill = QColor(249, 115, 22, 42)
        else:
            edge = QColor(34, 211, 238)  # cyan
            fill = QColor(34, 211, 238, 38)

        if selected:
            edge = QColor(250, 204, 21)  # yellow
            fill = QColor(250, 204, 21, 56)

        pen = QPen(edge, 4 if selected else 2)
        pen.setCosmetic(True)
        rect_item.setPen(pen)
        rect_item.setBrush(fill)

        font = QFont()
        font.setPointSize(10 if selected else 9)
        font.setBold(selected)
        text_item.setFont(font)
        text_item.setBrush(edge)

    def set_page_annotations(self, page_items: List[Dict], current_item_uuid: str) -> None:
        self._current_uuid = str(current_item_uuid or "")
        self._clear_overlays()
        if not page_items:
            return

        sorted_items = sorted(
            [x for x in page_items if isinstance(x, dict)],
            key=lambda x: (int(x.get("item_index", 0)), int(x.get("reading_order_hint", 0))),
        )

        for it in sorted_items:
            bbox = it.get("bbox_xyxy", [])
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                continue
            try:
                x1, y1, x2, y2 = [int(v) for v in bbox]
            except Exception:
                continue
            if x2 <= x1 or y2 <= y1:
                continue

            uuid_text = str(it.get("item_uuid", ""))
            item_type = str(it.get("type", "dialogue"))
            selected = uuid_text == self._current_uuid

            rect_item = QGraphicsRectItem(QRectF(float(x1), float(y1), float(x2 - x1), float(y2 - y1)))
            text_value = str(it.get("reading_order_hint", ""))
            text_item = QGraphicsSimpleTextItem(text_value)
            text_item.setPos(float(x1 + 2), float(y1 + 2))

            self._style_overlay(rect_item, text_item, item_type, selected)
            self.scene_obj.addItem(rect_item)
            self.scene_obj.addItem(text_item)
            self._overlay_items.append((rect_item, text_item))
            # Hit-test regions use the same scene coordinate system as click points.
            # Overlap rule: smallest bbox area wins.
            area = float(max(1, (x2 - x1) * (y2 - y1)))
            self._overlay_hit_regions.append((QRectF(float(x1), float(y1), float(x2 - x1), float(y2 - y1)), uuid_text, area))

    def _hit_test_item_uuid(self, scene_pos: QPointF) -> str:
        candidates: List[Tuple[float, str]] = []
        for rect, item_uuid, area in self._overlay_hit_regions:
            if rect.contains(scene_pos):
                candidates.append((area, item_uuid))
        if not candidates:
            return ""
        candidates.sort(key=lambda x: x[0])
        return str(candidates[0][1])

    def set_bbox(self, bbox_xyxy: Optional[List[int]]) -> None:
        # Backward compatible method; current implementation uses set_page_annotations().
        _ = bbox_xyxy

    def zoom(self, factor: float) -> None:
        self.scale(factor, factor)

    def reset_zoom(self) -> None:
        self.resetTransform()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            dy = event.angleDelta().y()
            if dy > 0:
                self.zoom(1.15)
            elif dy < 0:
                self.zoom(1 / 1.15)
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and callable(self.on_layer_item_clicked):
            scene_pos = self.mapToScene(event_pos_to_qpoint(event))
            item_uuid = self._hit_test_item_uuid(scene_pos)
            if item_uuid:
                self.on_layer_item_clicked(item_uuid)
                event.accept()
                return
        super().mousePressEvent(event)


class CropView(QGraphicsView):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.scene_obj = QGraphicsScene(self)
        self.setScene(self.scene_obj)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.BoundingRectViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setStyleSheet("background: #f0f0f0; border: 1px solid #000000;")

        self.image_item = QGraphicsPixmapItem()
        self.scene_obj.addItem(self.image_item)
        self.placeholder_item = self.scene_obj.addText("No crop")
        self.placeholder_item.setDefaultTextColor(Qt.lightGray)
        self.scene_obj.setSceneRect(QRectF(0, 0, 640, 480))
        self._fit_or_center_placeholder()

    def _fit_or_center_placeholder(self) -> None:
        if self.image_item.pixmap().isNull():
            self.resetTransform()
            view_rect = self.viewport().rect()
            text_rect = self.placeholder_item.boundingRect()
            cx = max(0.0, (float(view_rect.width()) - text_rect.width()) / 2.0)
            cy = max(0.0, (float(view_rect.height()) - text_rect.height()) / 2.0)
            self.placeholder_item.setPos(cx, cy)
            return
        self.reset_zoom(fit=True)

    def set_crop_pixmap(self, pixmap: QPixmap) -> None:
        self.image_item.setPixmap(pixmap)
        if pixmap.isNull():
            self.placeholder_item.setVisible(True)
            self.scene_obj.setSceneRect(QRectF(0, 0, 640, 480))
        else:
            self.placeholder_item.setVisible(False)
            self.scene_obj.setSceneRect(QRectF(pixmap.rect()))
        self._fit_or_center_placeholder()

    def zoom(self, factor: float) -> None:
        self.scale(factor, factor)

    def reset_zoom(self, fit: bool = False) -> None:
        self.resetTransform()
        if fit and not self.image_item.pixmap().isNull():
            self.fitInView(self.scene_obj.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.image_item.pixmap().isNull():
            self._fit_or_center_placeholder()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            dy = event.angleDelta().y()
            if dy > 0:
                self.zoom(1.15)
            elif dy < 0:
                self.zoom(1 / 1.15)
            event.accept()
            return
        super().wheelEvent(event)


# Reused concept from margin__descent_editor_pyqt.py::StatusPanel
class StatusPanel(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.lbl_auto = QLabel("Auto save: -")
        self.lbl_manual = QLabel("Manual save: -")
        self.lbl_object = QLabel("Item: 0 / 0")
        for lbl in (self.lbl_auto, self.lbl_manual, self.lbl_object):
            lbl.setStyleSheet("padding: 4px; border: 1px solid #444; border-radius: 3px;")
            layout.addWidget(lbl)

    def set_auto_saved(self, text: str) -> None:
        self.lbl_auto.setText(f"Auto save: {text}")

    def set_manual_saved(self, text: str) -> None:
        self.lbl_manual.setText(f"Manual save: {text}")

    def set_item_progress(self, current: int, total: int) -> None:
        self.lbl_object.setText(f"Item: {current} / {total}")


class ReviewToolWindow(QMainWindow):
    def __init__(self, work_dir: str, review_items_path: Optional[str] = None):
        super().__init__()
        self.work_dir = os.path.abspath(work_dir)
        self.review_items_path = (
            os.path.abspath(review_items_path)
            if review_items_path
            else os.path.join(self.work_dir, "review_items.json")
        )
        self.records_path = os.path.join(self.work_dir, "records.jsonl")
        self.latest_state_path = os.path.join(self.work_dir, "latest_state.json")
        self.markdown_path = os.path.join(self.work_dir, DEFAULT_MARKDOWN_FILENAME)
        self.markdown_blocks_path = os.path.join(self.work_dir, DEFAULT_MARKDOWN_BLOCKS_FILENAME)
        self.session_path = os.path.join(self.work_dir, ".session.json")

        self.items: List[Dict] = []
        self.item_index_by_uuid: Dict[str, int] = {}
        self.page_order: List[int] = []
        self.page_to_item_indices: Dict[int, List[int]] = {}
        self.page_last_item_uuid: Dict[int, str] = {}
        self.current_index = 0
        self.dirty = False
        self._updating_ui = False
        self._close_flushed = False
        self._layer_click_navigation_guard = False
        self._page_nav_guard = False
        self._page_edit_commit_guard = False
        self._session_page_dropdown_text = ""
        self._session_page_text_applied_once = False
        self._session_main_splitter_state_b64 = ""
        self._session_center_splitter_state_b64 = ""
        self._session_layout_dirty = False
        self._last_session_payload_signature = ""
        self.page_cache: OrderedDict[str, Tuple[QPixmap, int]] = OrderedDict()
        self.crop_cache: OrderedDict[str, Tuple[QPixmap, int]] = OrderedDict()
        self.page_cache_bytes = 0
        self.crop_cache_bytes = 0
        self.latest_state_items: Dict[str, Dict] = {}
        self.shortcuts: List[QShortcut] = []
        self.markdown_dirty = True
        self.markdown_state_dirty = False
        self.custom_blocks_dirty = False
        self.auto_blocks: List[Dict] = []
        self.custom_blocks: Dict[str, Dict] = {}
        self.custom_block_order: List[str] = []
        self.view_blocks: List[Dict] = []
        self._shown_page_mismatch_keys = set()
        self._last_shown_item_uuid = ""
        self._markdown_selection_navigation_guard = False
        self._ime_composing_obj_ids = set()
        self._ime_debug = str(os.getenv("REVIEW_IME_DEBUG", "")).strip().lower() in {"1", "true", "yes", "on"}
        self._app_event_filter_installed = False
        self.page_cache_limit = _env_int("REVIEW_PAGE_CACHE_LIMIT", DEFAULT_PAGE_CACHE_LIMIT)
        self.crop_cache_limit = _env_int("REVIEW_CROP_CACHE_LIMIT", DEFAULT_CROP_CACHE_LIMIT)
        self.page_cache_mb_limit = _env_int("REVIEW_PAGE_CACHE_MB", DEFAULT_PAGE_CACHE_MB, min_value=32, max_value=4096)
        self.crop_cache_mb_limit = _env_int("REVIEW_CROP_CACHE_MB", DEFAULT_CROP_CACHE_MB, min_value=16, max_value=2048)

        self.setWindowTitle("OCR Translation Review Tool (PySide6)")
        self._apply_default_window_geometry()

        self._load_review_items()
        self._build_ui()
        self._setup_shortcuts()
        self._load_latest_state_or_rebuild()
        self._load_markdown_custom_blocks()
        self._load_session()
        self._install_ime_event_filter()
        self._restore_splitter_states()
        self._show_current_item()

        self.auto_save_timer = QTimer(self)
        self.auto_save_timer.timeout.connect(self._on_autosave_timer)
        self.auto_save_timer.start(30000)  # 30珥덈쭏???먮룞 ???(湲곗〈 60珥?
        self.markdown_preview_timer = QTimer(self)
        self.markdown_preview_timer.setSingleShot(True)
        self.markdown_preview_timer.timeout.connect(self._sync_markdown_editor_with_state)
        self._sync_markdown_editor_with_state(force_reset=True, include_live_current=True)

    def _apply_default_window_geometry(self) -> None:
        # Default to 75% of current display. On FHD(1920x1080), this becomes 1440x810.
        fallback_w, fallback_h = 1440, 810
        self.setMinimumSize(960, 640)
        app = QApplication.instance()
        if app is None:
            self.resize(fallback_w, fallback_h)
            return

        screen = app.primaryScreen()
        if screen is None:
            self.resize(fallback_w, fallback_h)
            return

        geom = screen.availableGeometry()
        width = int(geom.width() * 0.75)
        height = int(geom.height() * 0.75)
        width = max(960, min(width, geom.width()))
        height = max(640, min(height, geom.height()))

        left = geom.x() + max(0, (geom.width() - width) // 2)
        top = geom.y() + max(0, (geom.height() - height) // 2)
        self.setGeometry(left, top, width, height)

    def _build_ui(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(6)

        nav_bar = QWidget()
        nav_layout = QHBoxLayout(nav_bar)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(6)
        self.btn_page_back = QPushButton("Go Prev")
        self.btn_page_forward = QPushButton("Go Next")
        self.combo_page = QComboBox()
        self.combo_page.setEditable(True)
        self.combo_page.setMinimumWidth(96)
        self.combo_page.setMaximumWidth(140)
        self.combo_page.setMaxVisibleItems(18)
        self.combo_page.setInsertPolicy(QComboBox.NoInsert)
        self.combo_page.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.combo_page.view().setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.combo_page.view().setMaximumHeight(320)
        page_edit = self.combo_page.lineEdit()
        if page_edit is not None:
            page_edit.setObjectName("combo_page_line_edit")
            page_edit.setAttribute(Qt.WA_InputMethodEnabled, True)
            page_edit.returnPressed.connect(self._on_page_edit_commit)
            page_edit.editingFinished.connect(self._on_page_edit_commit)

        self.btn_page_back.clicked.connect(self._on_page_back_clicked)
        self.btn_page_forward.clicked.connect(self._on_page_forward_clicked)
        self.combo_page.activated.connect(self._on_page_combo_activated)

        nav_layout.addWidget(self.btn_page_back)
        nav_layout.addWidget(self.btn_page_forward)
        nav_layout.addWidget(self.combo_page)
        nav_layout.addStretch(1)
        root_layout.addWidget(nav_bar)

        self.page_view = PageView()
        self.page_view.setMinimumWidth(360)
        self.page_view.on_layer_item_clicked = self._on_page_layer_item_clicked
        self.crop_view = CropView()
        self.markdown_model = MarkdownBlockModel(self)
        self.markdown_model.on_block_edited = self._on_markdown_block_edited
        self.markdown_view = MarkdownBlockListView()
        self.markdown_view.setModel(self.markdown_model)
        self.markdown_view.setItemDelegate(MarkdownBlockDelegate(self.markdown_view))
        self.markdown_view.on_add_block = self._on_markdown_add_block
        self.markdown_view.on_open_menu = self._on_markdown_open_menu
        self.markdown_view.on_move_block = self._on_markdown_move_block
        self.markdown_view.on_delete_row = self._delete_markdown_row_if_allowed
        markdown_sel = self.markdown_view.selectionModel()
        if markdown_sel is not None:
            markdown_sel.currentChanged.connect(self._on_markdown_current_changed)

        form_widget = QWidget()
        form_layout = QVBoxLayout(form_widget)
        form_layout.setContentsMargins(4, 4, 4, 4)
        form_layout.setSpacing(6)

        self.lbl_meta = QLabel("No item loaded")
        self.lbl_meta.setWordWrap(True)

        self.edit_source = QPlainTextEdit()
        self.edit_target = QPlainTextEdit()
        self.edit_annotation = QPlainTextEdit()
        self.edit_source.setObjectName("edit_source")
        self.edit_target.setObjectName("edit_target")
        self.edit_annotation.setObjectName("edit_annotation")
        self.edit_source.setAttribute(Qt.WA_InputMethodEnabled, True)
        self.edit_target.setAttribute(Qt.WA_InputMethodEnabled, True)
        self.edit_annotation.setAttribute(Qt.WA_InputMethodEnabled, True)

        self.edit_source.setPlaceholderText("source text")
        self.edit_target.setPlaceholderText("target text")
        self.edit_annotation.setPlaceholderText("final PDF annotation text")

        self.edit_source.setFixedHeight(90)
        self.edit_target.setFixedHeight(90)
        self.edit_annotation.setFixedHeight(90)

        form = QFormLayout()
        form.addRow("source", self.edit_source)
        form.addRow("target", self.edit_target)
        form.addRow("annotation", self.edit_annotation)

        btn_prev = QPushButton("Prev (Left/J)")
        btn_next = QPushButton("Next (Right/K)")
        btn_save = QPushButton("Save (Ctrl+S)")
        btn_prev.clicked.connect(self.go_prev)
        btn_next.clicked.connect(self.go_next)
        btn_save.clicked.connect(self.on_manual_save)
        nav_layout = QHBoxLayout()
        nav_layout.addWidget(btn_prev)
        nav_layout.addWidget(btn_next)
        nav_layout.addWidget(btn_save)

        self.status_panel = StatusPanel()
        self.status_panel.set_auto_saved("-")
        self.status_panel.set_manual_saved("-")

        guide = QLabel(
            "Shortcuts:\n"
            "Ctrl+S save\n"
            "Left/Right or J/K prev/next\n"
            "Shift+Up/Down reorder custom markdown row (Numpad 8/2 too)\n"
            "+/- zoom, Ctrl+0 reset, Ctrl+Wheel zoom"
        )
        guide.setWordWrap(True)
        guide.setStyleSheet("color: #6b7280;")

        form_layout.addWidget(self.lbl_meta)
        form_layout.addLayout(form)
        form_layout.addLayout(nav_layout)
        form_layout.addWidget(self.status_panel)
        form_layout.addWidget(guide)
        form_layout.addStretch(1)

        form_scroll = QScrollArea()
        form_scroll.setWidgetResizable(True)
        form_scroll.setWidget(form_widget)
        form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        form_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.center_splitter = QSplitter(Qt.Vertical)
        self.center_splitter.setChildrenCollapsible(False)
        self.center_splitter.addWidget(self.crop_view)
        self.center_splitter.addWidget(self.markdown_view)
        self.center_splitter.setSizes([480, 260])
        self.center_splitter.setStretchFactor(0, 2)
        self.center_splitter.setStretchFactor(1, 1)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self.page_view)
        self.main_splitter.addWidget(self.center_splitter)
        self.main_splitter.addWidget(form_scroll)
        self.main_splitter.setSizes([900, 620, 540])
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 2)
        self.main_splitter.setStretchFactor(2, 2)
        root_layout.addWidget(self.main_splitter)

        self.edit_source.textChanged.connect(self._on_form_changed)
        self.edit_target.textChanged.connect(self._on_form_changed)
        self.edit_annotation.textChanged.connect(self._on_form_changed)
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)
        self.center_splitter.splitterMoved.connect(self._on_splitter_moved)
        self._populate_page_combo()

    def _setup_shortcuts(self) -> None:
        shortcut_save = QShortcut(QKeySequence("Ctrl+S"), self)
        shortcut_save.activated.connect(self._on_shortcut_save)
        shortcut_zoom_reset = QShortcut(QKeySequence("Ctrl+0"), self)
        shortcut_zoom_reset.activated.connect(self._on_shortcut_reset_zoom)
        self.shortcuts.extend([shortcut_save, shortcut_zoom_reset])

    def _populate_page_combo(self) -> None:
        self._page_nav_guard = True
        try:
            self.combo_page.clear()
            for page_idx in self.page_order:
                self.combo_page.addItem(str(int(page_idx) + 1), int(page_idx))
        finally:
            self._page_nav_guard = False

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        self._session_layout_dirty = True

    def _debug_ime_log(self, message: str) -> None:
        if self._ime_debug:
            print(f"[IME_DEBUG] {message}", file=sys.stderr, flush=True)

    def _widget_debug_name(self, widget: Optional[QWidget]) -> str:
        if widget is None:
            return "<none>"
        name = widget.objectName() if hasattr(widget, "objectName") else ""
        cls = type(widget).__name__
        return f"{cls}({name})" if name else cls

    def _install_ime_event_filter(self) -> None:
        app = QApplication.instance()
        if app is None or self._app_event_filter_installed:
            return
        app.installEventFilter(self)
        self._app_event_filter_installed = True

    def _is_text_input_widget(self, widget: Optional[QWidget]) -> bool:
        if widget is None:
            return False
        return isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit))

    def _is_ime_composing_widget(self, widget: Optional[QWidget]) -> bool:
        if widget is None:
            return False
        owner = self._ime_owner_widget(widget)
        if owner is None:
            owner = widget
        cur = owner
        while cur is not None:
            if id(cur) in self._ime_composing_obj_ids:
                return True
            cur = cur.parentWidget()
        return False

    def _ime_owner_widget(self, widget: Optional[QWidget]) -> Optional[QWidget]:
        cur = widget
        while cur is not None:
            if self._is_text_input_widget(cur):
                return cur
            if isinstance(cur, QComboBox):
                if not cur.isEditable():
                    return None
                line_edit = cur.lineEdit()
                if line_edit is None:
                    return None
                probe = widget
                while probe is not None:
                    if probe is line_edit:
                        return line_edit
                    probe = probe.parentWidget()
                return None
            cur = cur.parentWidget()
        return None

    def _is_inline_markdown_editor_active(self) -> bool:
        focused = QApplication.focusWidget()
        if focused is None:
            return False
        return isinstance(focused, QLineEdit) and self.markdown_view.isAncestorOf(focused)

    def _set_plain_text_if_changed(self, editor: QPlainTextEdit, value: str, label: str, force: bool = False) -> bool:
        text = str(value or "")
        if editor.toPlainText() == text:
            self._debug_ime_log(f"{label}: skip setPlainText (same)")
            return False
        owner = self._ime_owner_widget(editor) or editor
        if self._is_ime_composing_widget(owner):
            self._debug_ime_log(
                f"{label}: skip setPlainText (owner composing, force={str(bool(force)).lower()})"
            )
            return False
        self._debug_ime_log(f"{label}: setPlainText (force={str(bool(force)).lower()})")
        editor.setPlainText(text)
        return True

    def _is_ime_toggle_key_event(self, event) -> bool:
        if event is None or not hasattr(event, "key"):
            return False
        key = int(event.key())
        mods = event.modifiers() if hasattr(event, "modifiers") else Qt.NoModifier

        key_hangul = getattr(Qt, "Key_Hangul", None)
        key_altgr = getattr(Qt, "Key_AltGr", None)
        group_switch_mod = getattr(Qt, "GroupSwitchModifier", Qt.NoModifier)
        native_scan_code = int(event.nativeScanCode()) if hasattr(event, "nativeScanCode") else 0
        native_virtual_key = int(event.nativeVirtualKey()) if hasattr(event, "nativeVirtualKey") else 0

        is_shift_space = (
            key == Qt.Key_Space
            and bool(mods & Qt.ShiftModifier)
            and not bool(mods & (Qt.ControlModifier | Qt.MetaModifier))
        )
        is_hangul = key_hangul is not None and key == int(key_hangul)
        # Right Alt may arrive as AltGr or as Key_Alt with platform-specific native codes.
        is_right_alt_native = (
            key == Qt.Key_Alt
            and (
                bool(mods & group_switch_mod)
                or native_virtual_key == 0xA5  # Windows VK_RMENU
                or native_scan_code in {108, 0x138, 541}  # common Linux/Windows Right Alt codes
            )
        )
        is_altgr = (key_altgr is not None and key == int(key_altgr)) or is_right_alt_native
        if self._ime_debug and is_altgr:
            self._debug_ime_log(
                f"detected RightAlt/AltGr path: key={key} mods={int(mods)} "
                f"native_vk={native_virtual_key} native_scan={native_scan_code}"
            )
        return bool(is_shift_space or is_hangul or is_altgr)

    def _focused_text_input_owner(self) -> Optional[QWidget]:
        focused = QApplication.focusWidget()
        if focused is None:
            return None
        cur = focused
        while cur is not None:
            if isinstance(cur, (QLineEdit, QPlainTextEdit, QTextEdit)):
                return cur
            if isinstance(cur, QComboBox):
                if not cur.isEditable():
                    return None
                line_edit = cur.lineEdit()
                if line_edit is None:
                    return None
                probe = focused
                while probe is not None:
                    if probe is line_edit:
                        return line_edit
                    probe = probe.parentWidget()
                return None
            cur = cur.parentWidget()
        return None

    def _apply_default_main_splitter_sizes(self) -> None:
        if hasattr(self, "main_splitter"):
            self.main_splitter.setSizes([900, 620, 540])

    def _ensure_left_image_panel_visible(self) -> None:
        if not hasattr(self, "main_splitter"):
            return
        sizes = self.main_splitter.sizes()
        if len(sizes) != 3:
            return
        total = sum(max(0, int(v)) for v in sizes)
        if total <= 0:
            self._apply_default_main_splitter_sizes()
            return
        left_now = max(0, int(sizes[0]))
        if left_now >= 220:
            return
        left_target = max(280, int(total * 0.35))
        remaining = max(0, total - left_target)
        center_target = max(220, int(remaining * 0.55))
        right_target = max(220, remaining - center_target)
        if center_target + right_target > remaining:
            right_target = max(160, remaining - center_target)
            center_target = max(160, remaining - right_target)
        self.main_splitter.setSizes([left_target, center_target, right_target])

    def _restore_splitter_states(self) -> None:
        # Fallback to default splitter sizes if restore data is absent or invalid.
        main_b64 = str(self._session_main_splitter_state_b64 or "").strip()
        center_b64 = str(self._session_center_splitter_state_b64 or "").strip()
        if not main_b64 and not center_b64:
            self._apply_default_main_splitter_sizes()
            self._ensure_left_image_panel_visible()
            return
        try:
            if center_b64:
                center_state = qbytearray_from_b64_text(center_b64)
                if not center_state.isEmpty():
                    self.center_splitter.restoreState(center_state)
            if main_b64:
                main_state = qbytearray_from_b64_text(main_b64)
                if not main_state.isEmpty():
                    self.main_splitter.restoreState(main_state)
        except Exception:
            # Keep default layout on any restore failure.
            self._apply_default_main_splitter_sizes()
        self._ensure_left_image_panel_visible()

    def _current_page_index(self) -> int:
        if not self.items:
            return 0
        return int(self.items[self.current_index].get("page_index", 0))

    def _update_page_nav_ui(self) -> None:
        if not self.items or not self.page_order:
            self.btn_page_back.setEnabled(False)
            self.btn_page_forward.setEnabled(False)
            return
        page_idx = self._current_page_index()
        pos = self.page_order.index(page_idx) if page_idx in self.page_order else 0
        self.btn_page_back.setEnabled(pos > 0)
        self.btn_page_forward.setEnabled(pos < len(self.page_order) - 1)

        self._page_nav_guard = True
        try:
            current_data = self.combo_page.currentData()
            try:
                current_page_data_idx = int(current_data)
            except Exception:
                current_page_data_idx = None

            page_edit = self.combo_page.lineEdit()
            page_edit_busy = bool(page_edit and (page_edit.hasFocus() or self._is_ime_composing_widget(page_edit)))
            combo_idx = self.combo_page.findData(page_idx)
            if not page_edit_busy and combo_idx >= 0 and self.combo_page.currentIndex() != combo_idx:
                self._debug_ime_log("combo_page: setCurrentIndex(programmatic)")
                self.combo_page.setCurrentIndex(combo_idx)
            display_text = str(page_idx + 1)
            if self._session_page_dropdown_text and not self._session_page_text_applied_once:
                restored_idx = self._parse_page_input_to_index(self._session_page_dropdown_text)
                if restored_idx == page_idx:
                    if (not page_edit_busy) and self.combo_page.currentText() != self._session_page_dropdown_text:
                        self._debug_ime_log("combo_page: setEditText(session_restore)")
                        self.combo_page.setEditText(self._session_page_dropdown_text)
                    self._session_page_text_applied_once = True
                    self._session_page_dropdown_text = ""
                    return
                self._session_page_text_applied_once = True
                self._session_page_dropdown_text = ""

            # No-op priority: if current combo page-index already matches target, skip text rewrite.
            if current_page_data_idx == page_idx:
                return
            if page_edit_busy:
                self._debug_ime_log("combo_page: skip setEditText (focused/composing)")
                return
            if self.combo_page.currentText() != display_text:
                self._debug_ime_log("combo_page: setEditText(nav_sync)")
                self.combo_page.setEditText(display_text)
        finally:
            self._page_nav_guard = False

    def _parse_page_input_to_index(self, text: str) -> Optional[int]:
        raw = str(text or "").strip()
        if not raw:
            return None
        if raw.isdigit():
            value = int(raw)
            return max(0, value - 1)
        m = re.search(r"(\d+)", raw)
        if m:
            return max(0, int(m.group(1)) - 1)
        return None

    def _on_page_combo_activated(self, combo_row: int) -> None:
        if self._page_nav_guard:
            return
        page_idx = self.combo_page.itemData(combo_row)
        try:
            target_page = int(page_idx)
        except Exception:
            return
        self._jump_to_page(target_page)

    def _on_page_edit_commit(self) -> None:
        if self._page_nav_guard or self._page_edit_commit_guard:
            return
        page_edit = self.combo_page.lineEdit()
        if page_edit is not None and self._is_ime_composing_widget(page_edit):
            self._debug_ime_log("combo_page: ignore commit while IME composing")
            return
        self._page_edit_commit_guard = True
        try:
            page_idx = self._parse_page_input_to_index(self.combo_page.currentText())
            if page_idx is None or not self.page_order:
                # Explicitly restore visible text when input is invalid/empty.
                self._page_nav_guard = True
                try:
                    self._debug_ime_log("combo_page: setEditText(invalid_input_restore)")
                    self.combo_page.setEditText(str(self._current_page_index() + 1))
                finally:
                    self._page_nav_guard = False
                self._update_page_nav_ui()
                return
            min_page = self.page_order[0]
            max_page = self.page_order[-1]
            page_idx = max(min_page, min(max_page, page_idx))
            self._jump_to_page(page_idx)
        finally:
            self._page_edit_commit_guard = False

    def _on_page_back_clicked(self) -> None:
        if not self.page_order or not self.items:
            return
        cur_page = self._current_page_index()
        if cur_page not in self.page_order:
            return
        pos = self.page_order.index(cur_page)
        if pos <= 0:
            return
        self._jump_to_page(self.page_order[pos - 1])

    def _on_page_forward_clicked(self) -> None:
        if not self.page_order or not self.items:
            return
        cur_page = self._current_page_index()
        if cur_page not in self.page_order:
            return
        pos = self.page_order.index(cur_page)
        if pos >= len(self.page_order) - 1:
            return
        self._jump_to_page(self.page_order[pos + 1])

    def _jump_to_page(self, target_page_index: int) -> None:
        if not self.items:
            return
        target_page_index = int(target_page_index)
        current_page = self._current_page_index()
        if target_page_index == current_page:
            self._update_page_nav_ui()
            return

        action = "navigate_next" if target_page_index > current_page else "navigate_prev"
        self._flush_current(action, force_record=True)

        next_item_idx = self._item_index_for_page(target_page_index)
        if next_item_idx is None:
            self._update_page_nav_ui()
            return
        if next_item_idx == self.current_index:
            self._update_page_nav_ui()
            return
        self.current_index = next_item_idx
        self._show_current_item()

    def _on_shortcut_save(self) -> None:
        if self._has_text_input_focus():
            return
        self.on_manual_save()

    def _on_shortcut_reset_zoom(self) -> None:
        if self._has_text_input_focus():
            return
        self._active_image_view().reset_zoom()

    def _focus_target_end(self, clear_selection: bool = False) -> None:
        self.edit_target.setFocus()
        cursor = self.edit_target.textCursor()
        if self.edit_target.toPlainText():
            cursor.movePosition(QTextCursor.End)
        if clear_selection:
            cursor.clearSelection()
        self.edit_target.setTextCursor(cursor)

    def _on_page_layer_item_clicked(self, item_uuid: str) -> None:
        if self._layer_click_navigation_guard:
            return
        self._layer_click_navigation_guard = True
        try:
            moved = self._navigate_to_item_by_uuid(item_uuid, focus_kr=True)
            if not moved:
                uid = str(item_uuid or "").strip()
                target_index = self.item_index_by_uuid.get(uid, -1)
                if target_index == self.current_index:
                    # Same-item reclick: no move/save/render. Focus only.
                    self._focus_target_end(clear_selection=True)
        finally:
            self._layer_click_navigation_guard = False

    def _navigate_to_item_by_uuid(self, item_uuid: str, focus_kr: bool = False) -> bool:
        uid = str(item_uuid or "").strip()
        if not uid:
            return False
        target_index = self.item_index_by_uuid.get(uid, -1)
        if target_index < 0:
            return False
        if target_index == self.current_index:
            return False

        action = "navigate_next" if target_index > self.current_index else "navigate_prev"
        self._flush_current(action, force_record=True)
        self.current_index = target_index
        self._show_current_item()
        if focus_kr:
            self._focus_target_end(clear_selection=True)
        return True

    def _on_markdown_current_changed(self, current: QModelIndex, previous: QModelIndex) -> None:
        if self._markdown_selection_navigation_guard:
            return
        if not current.isValid():
            return
        row = current.row()
        if not (0 <= row < len(self.markdown_model.blocks)):
            return
        block = self.markdown_model.blocks[row]
        if str(block.get("source", "")) != "auto_item":
            return
        item_uuid = str(block.get("item_uuid", "")).strip()
        if not item_uuid:
            return
        self._markdown_selection_navigation_guard = True
        try:
            self._navigate_to_item_by_uuid(item_uuid, focus_kr=False)
        finally:
            self._markdown_selection_navigation_guard = False

    def _find_markdown_row_by_item_uuid(self, item_uuid: str) -> int:
        uid = str(item_uuid or "").strip()
        if not uid:
            return -1
        blocks = list(getattr(self.markdown_model, "blocks", []) or [])
        for i, block in enumerate(blocks):
            if str(block.get("source", "")) != "auto_item":
                continue
            if str(block.get("item_uuid", "")).strip() == uid:
                return i
        return -1

    def _sync_markdown_selection_to_current_item(self) -> None:
        if not self.items:
            return
        item_uuid = str(self.items[self.current_index].get("item_uuid", "")).strip()
        if not item_uuid:
            return
        row = self._find_markdown_row_by_item_uuid(item_uuid)
        if row < 0:
            return
        idx = self.markdown_model.index(row, 0)
        if not idx.isValid():
            return

        self._markdown_selection_navigation_guard = True
        try:
            if self.markdown_view.currentIndex() != idx:
                self.markdown_view.setCurrentIndex(idx)
            sel = self.markdown_view.selectionModel()
            if sel is not None:
                sel.setCurrentIndex(idx, QItemSelectionModel.ClearAndSelect)
            self.markdown_view.scrollTo(idx, QAbstractItemView.PositionAtCenter)
        finally:
            self._markdown_selection_navigation_guard = False

    def _active_image_view(self):
        focused = QApplication.focusWidget()
        if focused is not None:
            if focused is self.crop_view or self.crop_view.isAncestorOf(focused):
                return self.crop_view
            if focused is self.page_view or self.page_view.isAncestorOf(focused):
                return self.page_view
        return self.page_view

    def _items_for_current_page(self, current_item: Dict) -> List[Dict]:
        page_id = str(current_item.get("page_id", "")).strip()
        source_path = str(current_item.get("source_path", "")).strip()
        page_index = int(current_item.get("page_index", 0))

        page_items: List[Dict] = []
        for it in self.items:
            if not isinstance(it, dict):
                continue
            it_page_id = str(it.get("page_id", "")).strip()
            it_source = str(it.get("source_path", "")).strip()
            it_page_idx = int(it.get("page_index", 0))
            if (page_id and it_page_id == page_id) or \
               (not page_id and source_path and it_source == source_path) or \
               (not page_id and not source_path and it_page_idx == page_index):
                page_items.append(it)
        page_items.sort(key=lambda x: int(x.get("item_index", 0)))
        return page_items

    def _make_current_override(self, include_live_current: bool) -> Dict[str, Dict]:
        current_override: Dict[str, Dict] = {}
        if include_live_current and self.items and not self._updating_ui:
            current_item = self.items[self.current_index]
            current_uuid = str(current_item.get("item_uuid", "")).strip()
            if current_uuid:
                live_payload = self._read_form_payload()
                live_payload["updated_at"] = now_iso()
                current_override[current_uuid] = live_payload
        return current_override

    def _image_page_no_from_source_path(self, source_path: str) -> Optional[int]:
        path = str(source_path or "").strip()
        if not path:
            return None
        base = os.path.basename(path)
        m = re.search(r"page[-_]?0*(\d+)", base, re.IGNORECASE)
        if m:
            try:
                return max(1, int(m.group(1)))
            except Exception:
                return None
        return None

    def _resolve_effective_page_no(self, item: Dict) -> Tuple[int, Optional[str]]:
        page_index = int(item.get("page_index", 0))
        from_index = page_index + 1
        source_path = str(item.get("source_path", "")).strip()
        from_image = self._image_page_no_from_source_path(source_path)
        if from_image is None:
            return from_index, None
        if from_image != from_index:
            msg = (
                f"page_index({from_index}) != image_page({from_image})\n"
                f"source_path={source_path}\n"
                "이미지 파일 쪽수를 우선 적용합니다."
            )
            return from_image, msg
        return from_image, None

    def _warn_page_mismatch_batch(self, msgs: List[str]) -> None:
        if not msgs:
            return
        new_msgs: List[str] = []
        for msg in msgs:
            if not msg or msg in self._shown_page_mismatch_keys:
                continue
            self._shown_page_mismatch_keys.add(msg)
            new_msgs.append(msg)
        if not new_msgs:
            return

        preview_limit = 6
        body = "\n\n".join(new_msgs[:preview_limit])
        remain = len(new_msgs) - preview_limit
        if remain > 0:
            body += f"\n\n... and {remain} more"
        QMessageBox.warning(
            self,
            "Page Number Mismatch",
            "page_index and image page number mismatch detected. Using image page number first.\n\n" + body,
        )

    def _build_auto_blocks(self, include_live_current: bool = False, emit_page_mismatch_warning: bool = True) -> List[Dict]:
        current_override = self._make_current_override(include_live_current)
        blocks: List[Dict] = []
        current_page_no = None
        mismatch_msgs: List[str] = []
        for item in self.items:
            if not isinstance(item, dict):
                continue
            item_uuid = str(item.get("item_uuid", "")).strip()
            if not item_uuid:
                continue
            payload = current_override.get(
                item_uuid,
                self.latest_state_items.get(item_uuid, editable_payload_from_item(item)),
            )
            if not isinstance(payload, dict):
                payload = editable_payload_from_item(item)

            target = str(payload.get("target", payload.get("kr_corpus", ""))).strip()
            annotation = str(payload.get("annotation", "")).strip()
            out_text = target if target else annotation
            if not out_text:
                continue

            page_index = int(item.get("page_index", 0))
            effective_page_no, mismatch_msg = self._resolve_effective_page_no(item)
            if mismatch_msg:
                mismatch_msgs.append(mismatch_msg)
            if current_page_no != effective_page_no:
                blocks.append(
                    {
                        "id": f"auto:header:{effective_page_no}",
                        "source": "auto_header",
                        "kind": "heading",
                        "page_index": page_index,
                        "line": f"[pdf {effective_page_no}쪽]",
                    }
                )
                current_page_no = effective_page_no

            blocks.append(
                {
                    "id": f"auto:item:{item_uuid}",
                    "source": "auto_item",
                    "kind": "bullet",
                    "page_index": page_index,
                    "item_uuid": item_uuid,
                    "text": out_text,
                }
            )
        if emit_page_mismatch_warning:
            self._warn_page_mismatch_batch(mismatch_msgs)
        return blocks

    def _merge_view_blocks(self, auto_blocks: List[Dict]) -> List[Dict]:
        # Merge deterministically: start with auto blocks, then insert custom blocks
        # in persisted order after their anchor id (anchor may reference auto/custom).
        view: List[Dict] = list(auto_blocks)
        order = [x for x in self.custom_block_order if x in self.custom_blocks]

        leading_insert_offset = 0
        for cid in order:
            block = self.custom_blocks.get(cid)
            if not isinstance(block, dict):
                continue
            b = dict(block)
            anchor = str(b.get("anchor_after_id", "")).strip()
            if not anchor:
                insert_at = leading_insert_offset
                leading_insert_offset += 1
            else:
                insert_at = len(view)
                for i, it in enumerate(view):
                    if str(it.get("id", "")) == anchor:
                        insert_at = i + 1
                if insert_at <= leading_insert_offset:
                    leading_insert_offset += 1
            view.insert(insert_at, b)
        return view

    def _preserve_existing_markdown_order(self, fresh_blocks: List[Dict]) -> List[Dict]:
        if not fresh_blocks:
            return []
        existing_blocks: List[Dict] = []
        if hasattr(self, "markdown_model") and isinstance(getattr(self.markdown_model, "blocks", None), list):
            existing_blocks = list(self.markdown_model.blocks)
        if not existing_blocks:
            existing_blocks = list(self.view_blocks)
        if not existing_blocks:
            return list(fresh_blocks)

        pos_by_key: Dict[Tuple[str, str], List[int]] = {}
        for i, b in enumerate(fresh_blocks):
            key = (str(b.get("id", "")), str(b.get("source", "")))
            pos_by_key.setdefault(key, []).append(i)

        used = [False] * len(fresh_blocks)
        next_pos_by_key: Dict[Tuple[str, str], int] = {}
        ordered: List[Dict] = []
        for old_b in existing_blocks:
            key = (str(old_b.get("id", "")), str(old_b.get("source", "")))
            positions = pos_by_key.get(key)
            if not positions:
                continue
            ptr = int(next_pos_by_key.get(key, 0))
            if ptr >= len(positions):
                continue
            idx = positions[ptr]
            next_pos_by_key[key] = ptr + 1
            if used[idx]:
                continue
            used[idx] = True
            ordered.append(fresh_blocks[idx])

        for i, b in enumerate(fresh_blocks):
            if not used[i]:
                ordered.append(b)
        return ordered if len(ordered) == len(fresh_blocks) else list(fresh_blocks)

    def _sync_markdown_editor_with_state(self, force_reset: bool = False, include_live_current: bool = True) -> None:
        if not force_reset and (self._is_inline_markdown_editor_active() or self._is_ime_composing_widget(QApplication.focusWidget())):
            self._debug_ime_log("markdown_sync: delayed while inline editor is active/composing")
            self.markdown_dirty = True
            return
        auto_blocks = self._build_auto_blocks(
            include_live_current=include_live_current,
            emit_page_mismatch_warning=include_live_current,
        )
        view_blocks = self._merge_view_blocks(auto_blocks)
        view_blocks = self._preserve_existing_markdown_order(view_blocks)
        if force_reset:
            self.auto_blocks = auto_blocks
            self.view_blocks = view_blocks
            self._debug_ime_log("markdown_sync: set_blocks_reset(force)")
            self.markdown_model.set_blocks_reset(view_blocks)
            self.markdown_dirty = False
            return

        # Fast path: only update current auto-item line text using dataChanged.
        changed = False
        self.auto_blocks = auto_blocks
        if len(view_blocks) == len(self.view_blocks):
            for i, (old_b, new_b) in enumerate(zip(self.view_blocks, view_blocks)):
                if str(old_b.get("id", "")) != str(new_b.get("id", "")):
                    changed = True
                    break
                if not blocks_effectively_equal(old_b, new_b):
                    self.view_blocks[i] = new_b
                    self._debug_ime_log(f"markdown_sync: update_row_block(row={i})")
                    self.markdown_model.update_row_block(i, new_b)
        else:
            changed = True

        if changed:
            self.view_blocks = view_blocks
            self._debug_ime_log("markdown_sync: set_blocks_reset(changed)")
            self.markdown_model.set_blocks_reset(view_blocks)
        self.markdown_dirty = False

    def _schedule_markdown_preview_update(self) -> None:
        self.markdown_dirty = True
        self.markdown_preview_timer.start(120)

    def _render_markdown_from_blocks(self, blocks: List[Dict]) -> str:
        lines: List[str] = []
        for block in blocks:
            line = markdown_line_from_block(block).rstrip()
            if not line:
                continue
            lines.append(line)
        return "\n".join(lines).strip() + ("\n" if lines else "")

    def _save_markdown_custom_blocks(self) -> None:
        if not self.custom_blocks_dirty:
            return
        rows = []
        for cid in self.custom_block_order:
            block = self.custom_blocks.get(cid)
            if not isinstance(block, dict):
                continue
            rows.append(
                {
                    "id": str(block.get("id", "")),
                    "kind": str(block.get("kind", "paragraph")),
                    "text": str(block.get("text", "")),
                    "anchor_after_id": str(block.get("anchor_after_id", "")),
                }
            )
        payload = {"version": 1, "updated_at": now_iso(), "custom_blocks": rows}
        save_json(self.markdown_blocks_path, payload)
        self.custom_blocks_dirty = False

    def _load_markdown_custom_blocks(self) -> None:
        data = load_json(self.markdown_blocks_path)
        rows = data.get("custom_blocks", []) if isinstance(data, dict) else []
        self.custom_blocks = {}
        self.custom_block_order = []
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                cid = str(row.get("id", "")).strip() or f"custom:{make_uuid()}"
                kind = str(row.get("kind", "paragraph"))
                if kind not in {"paragraph", "bullet", "heading"}:
                    kind = "paragraph"
                block = {
                    "id": cid,
                    "source": "custom",
                    "kind": kind,
                    "text": str(row.get("text", "")),
                    "anchor_after_id": str(row.get("anchor_after_id", "")),
                }
                self.custom_blocks[cid] = block
                self.custom_block_order.append(cid)
        self.custom_blocks_dirty = False

    def _sync_custom_anchors_from_view(self) -> None:
        blocks = self.markdown_model.blocks
        self.view_blocks = list(blocks)
        self.custom_block_order = []
        prev_id = ""
        for block in blocks:
            bid = str(block.get("id", ""))
            if str(block.get("source", "")) == "custom":
                cid = bid
                if cid in self.custom_blocks:
                    self.custom_blocks[cid]["anchor_after_id"] = prev_id
                    self.custom_blocks[cid]["kind"] = str(block.get("kind", "paragraph"))
                    self.custom_blocks[cid]["text"] = str(block.get("text", ""))
                    self.custom_block_order.append(cid)
            if bid:
                prev_id = bid

    def _on_markdown_add_block(self, row: int, above: bool) -> None:
        if row < 0 or row >= len(self.markdown_model.blocks):
            return
        target = self.markdown_model.blocks[row]
        prev_id = ""
        if above and row > 0:
            prev_id = str(self.markdown_model.blocks[row - 1].get("id", ""))
        elif not above:
            prev_id = str(target.get("id", ""))

        cid = f"custom:{make_uuid()}"
        block = {
            "id": cid,
            "source": "custom",
            "kind": "paragraph",
            "text": "",
            "anchor_after_id": prev_id,
        }
        insert_row = row if above else row + 1
        self.custom_blocks[cid] = dict(block)
        self.markdown_model.insert_row_block(insert_row, dict(block))
        self.markdown_view.setCurrentIndex(self.markdown_model.index(insert_row, 0))
        self.markdown_view.edit(self.markdown_model.index(insert_row, 0))
        self._sync_custom_anchors_from_view()
        self.custom_blocks_dirty = True
        self.markdown_dirty = True
        self.markdown_state_dirty = True
        self.dirty = True

    def _on_markdown_move_block(self, src: int, dst: int) -> bool:
        if src < 0 or dst < 0 or src >= len(self.markdown_model.blocks) or dst >= len(self.markdown_model.blocks):
            return False
        moved = self.markdown_model.move_row_block(src, dst)
        if moved:
            self._sync_custom_anchors_from_view()
            self.custom_blocks_dirty = True
            self.markdown_dirty = True
            self.markdown_state_dirty = True
            self.dirty = True
            self.markdown_view.viewport().update()
        return moved

    def _prev_custom_row(self, row: int) -> Optional[int]:
        for i in range(row - 1, -1, -1):
            if str(self.markdown_model.blocks[i].get("source", "")) == "custom":
                return i
        return None

    def _next_custom_row(self, row: int) -> Optional[int]:
        for i in range(row + 1, len(self.markdown_model.blocks)):
            if str(self.markdown_model.blocks[i].get("source", "")) == "custom":
                return i
        return None

    def _is_custom_markdown_row(self, row: int) -> bool:
        if not (0 <= row < len(self.markdown_model.blocks)):
            return False
        return str(self.markdown_model.blocks[row].get("source", "")) == "custom"

    def _resolve_custom_row_for_move(self, clicked_row: int) -> Optional[int]:
        if 0 <= clicked_row < len(self.markdown_model.blocks):
            return clicked_row
        idx = self.markdown_view.currentIndex()
        current_row = idx.row() if idx.isValid() else -1
        if 0 <= current_row < len(self.markdown_model.blocks):
            return current_row
        return None

    def _move_custom_row_from_context(self, clicked_row: int, step: int) -> bool:
        if step not in (-1, 1):
            return False
        src = self._resolve_custom_row_for_move(clicked_row)
        if src is None:
            return False
        dst = src + step
        if not (0 <= dst < len(self.markdown_model.blocks)):
            return False
        moved_block = self.markdown_model.blocks[src]
        moved_id = str(moved_block.get("id", ""))
        if not self._on_markdown_move_block(src, dst):
            return False
        target_row = dst
        if moved_id:
            for i, b in enumerate(self.markdown_model.blocks):
                if str(b.get("id", "")) == moved_id:
                    target_row = i
                    break
        idx = self.markdown_model.index(target_row, 0)
        self.markdown_view.setCurrentIndex(idx)
        if self.markdown_view.selectionModel() is not None:
            self.markdown_view.selectionModel().setCurrentIndex(idx, QItemSelectionModel.ClearAndSelect)
        self.markdown_view.scrollTo(idx, QAbstractItemView.PositionAtCenter)
        self.markdown_view.setFocus()
        return True

    def _on_markdown_open_menu(self, row: int, global_pos) -> None:
        if not (0 <= row < len(self.markdown_model.blocks)):
            return
        move_row = self._resolve_custom_row_for_move(row)
        menu = QMenu(self)
        add_above = menu.addAction("위에 추가")
        add_below = menu.addAction("아래에 추가")
        move_up = menu.addAction("위로 이동")
        move_down = menu.addAction("아래로 이동")
        delete_action = menu.addAction("삭제")
        move_up.setEnabled(move_row is not None and move_row > 0)
        move_down.setEnabled(move_row is not None and move_row < (len(self.markdown_model.blocks) - 1))
        action = menu.exec(global_pos)
        if action == add_above:
            self._on_markdown_add_block(row, True)
            return
        if action == add_below:
            self._on_markdown_add_block(row, False)
            return
        if action == move_up:
            if not self._move_custom_row_from_context(row, -1):
                QMessageBox.information(
                    self,
                    "이동 불가",
                    "위로 이동할 블록이 없습니다.",
                )
            return
        if action == move_down:
            if not self._move_custom_row_from_context(row, 1):
                QMessageBox.information(
                    self,
                    "이동 불가",
                    "아래로 이동할 블록이 없습니다.",
                )
            return
        if action == delete_action:
            self._delete_markdown_row_if_allowed(row)
            return

    def _on_markdown_block_edited(self, row: int, block: Dict) -> None:
        self._debug_ime_log(f"markdown_block_edited: row={row} source={str(block.get('source', ''))}")
        source = str(block.get("source", ""))
        if source == "custom":
            bid = str(block.get("id", ""))
            if bid in self.custom_blocks:
                self.custom_blocks[bid]["text"] = str(block.get("text", ""))
            self._sync_custom_anchors_from_view()
            self.custom_blocks_dirty = True
            self.markdown_dirty = True
            self.markdown_state_dirty = True
            self.dirty = True
            return

        if source == "auto_item":
            item_uuid = str(block.get("item_uuid", "")).strip()
            if not item_uuid:
                return
            row_state = self.latest_state_items.get(item_uuid)
            if not isinstance(row_state, dict):
                item_idx = self.item_index_by_uuid.get(item_uuid, -1)
                if 0 <= item_idx < len(self.items):
                    row_state = editable_payload_from_item(self.items[item_idx])
                else:
                    row_state = {}
            row_state["target"] = str(block.get("text", ""))
            self.latest_state_items[item_uuid] = row_state
            item_idx = self.item_index_by_uuid.get(item_uuid, -1)
            if 0 <= item_idx < len(self.items):
                self.items[item_idx]["target"] = str(block.get("text", ""))
                self.items[item_idx]["updated_at"] = now_iso()
            if item_idx == self.current_index and not self._updating_ui:
                if self._is_ime_composing_widget(self.edit_target):
                    self._debug_ime_log("edit_target: skip mirror setPlainText (IME composing)")
                else:
                    self._updating_ui = True
                    self._set_plain_text_if_changed(self.edit_target, str(block.get("text", "")), "edit_target")
                    self._updating_ui = False
            self.dirty = True
            self.markdown_state_dirty = True
            self._schedule_markdown_preview_update()

    def _delete_markdown_row_if_allowed(self, row: int) -> bool:
        if not (0 <= row < len(self.markdown_model.blocks)):
            return False
        block = self.markdown_model.blocks[row]
        if str(block.get("source", "")) != "custom":
            return False
        bid = str(block.get("id", ""))
        removed = self.markdown_model.remove_row_block(row)
        if not removed:
            return False
        self.custom_blocks.pop(bid, None)
        self.custom_block_order = [x for x in self.custom_block_order if x != bid]
        self._sync_custom_anchors_from_view()
        self.custom_blocks_dirty = True
        self.markdown_dirty = True
        self.markdown_state_dirty = True
        self.dirty = True

        total = len(self.markdown_model.blocks)
        if total <= 0:
            self.markdown_view.clearSelection()
            self.markdown_view.setCurrentIndex(QModelIndex())
        else:
            target_row = row if row < total else (total - 1)
            target_row = max(0, target_row)
            idx = self.markdown_model.index(target_row, 0)
            self.markdown_view.setCurrentIndex(idx)
            if self.markdown_view.selectionModel() is not None:
                self.markdown_view.selectionModel().setCurrentIndex(idx, QItemSelectionModel.ClearAndSelect)
        self.markdown_view.setFocus()
        return True

    def _save_markdown_snapshot(self) -> None:
        os.makedirs(self.work_dir, exist_ok=True)
        self._sync_markdown_editor_with_state(force_reset=False, include_live_current=False)
        markdown_text = self._render_markdown_from_blocks(self.markdown_model.blocks)
        with open(self.markdown_path, "w", encoding="utf-8") as f:
            f.write(markdown_text)
        self._save_markdown_custom_blocks()

    def _load_review_items(self) -> None:
        data = load_json(self.review_items_path)
        raw_items = data.get("items", []) if isinstance(data, dict) else []
        if not isinstance(raw_items, list) or not raw_items:
            raise FileNotFoundError(f"review_items not found or empty: {self.review_items_path}")

        norm_items: List[Dict] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            item_uuid = str(item.get("item_uuid", "")).strip() or make_uuid()
            bbox = item.get("bbox_xyxy", [])
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                continue
            try:
                x1, y1, x2, y2 = [int(v) for v in bbox]
            except Exception:
                continue
            if x2 <= x1 or y2 <= y1:
                continue

            entry = dict(item)
            entry["item_uuid"] = item_uuid
            entry["bbox_xyxy"] = [x1, y1, x2, y2]
            item_index = int(item.get("item_index", 0))
            entry["reading_order_hint"] = normalize_reading_order_hint(
                item.get("reading_order_hint", item_index + 1),
                item_index + 1,
            )
            entry["updated_at"] = str(item.get("updated_at", "") or now_iso())
            entry["source"] = str(item.get("source", item.get("jp_transcript", item.get("mangaocr_raw", ""))))
            entry["target"] = str(item.get("target", item.get("kr_corpus", "")))
            entry["annotation"] = str(item.get("annotation", ""))
            norm_items.append(entry)

        # Preserve prepared order (page_index/item_index), never bbox-based reorder.
        norm_items.sort(key=lambda x: (int(x.get("page_index", 0)), int(x.get("item_index", 0))))
        self.items = norm_items
        self.item_index_by_uuid = {str(it["item_uuid"]): i for i, it in enumerate(self.items)}
        self._rebuild_page_index()

    def _rebuild_page_index(self) -> None:
        self.page_to_item_indices = {}
        for idx, item in enumerate(self.items):
            page_idx = int(item.get("page_index", 0))
            self.page_to_item_indices.setdefault(page_idx, []).append(idx)
        self.page_order = sorted(self.page_to_item_indices.keys())

    def _first_item_index_of_page(self, page_index: int) -> Optional[int]:
        rows = self.page_to_item_indices.get(int(page_index), [])
        if not rows:
            return None
        return int(rows[0])

    def _item_index_for_page(self, page_index: int) -> Optional[int]:
        page_index = int(page_index)
        rows = self.page_to_item_indices.get(page_index, [])
        if not rows:
            return None
        remembered_uuid = str(self.page_last_item_uuid.get(page_index, "")).strip()
        if remembered_uuid and remembered_uuid in self.item_index_by_uuid:
            idx = self.item_index_by_uuid[remembered_uuid]
            if idx in rows:
                return int(idx)
        return int(rows[0])

    def _load_latest_state_or_rebuild(self) -> None:
        latest = load_json(self.latest_state_path)
        if not latest or not isinstance(latest.get("items"), dict):
            latest = rebuild_latest_from_records(self.records_path)
        items_state = latest.get("items", {})
        if isinstance(items_state, dict):
            for item in self.items:
                item_uuid = str(item.get("item_uuid", ""))
                row = items_state.get(item_uuid)
                if not isinstance(row, dict):
                    continue
                item["source"] = str(row.get("source", row.get("jp_transcript", row.get("mangaocr_raw", item.get("source", "")))))
                item["target"] = str(row.get("target", row.get("kr_corpus", item.get("target", ""))))
                item["annotation"] = str(row.get("annotation", item.get("annotation", "")))
                item["reading_order_hint"] = normalize_reading_order_hint(
                    row.get("reading_order_hint", item.get("reading_order_hint", int(item.get("item_index", 0)) + 1)),
                    int(item.get("item_index", 0)) + 1,
                )
                item["updated_at"] = str(row.get("updated_at", item.get("updated_at", now_iso())))

        # Keep a persistent latest-state map to avoid rebuilding a large dict on every save.
        self.latest_state_items = {}
        for item in self.items:
            item_uuid = str(item.get("item_uuid", "")).strip()
            if not item_uuid:
                continue
            self.latest_state_items[item_uuid] = editable_payload_from_item(item)

        latest_uuid = str(latest.get("current_item_uuid", "")).strip()
        if latest_uuid and latest_uuid in self.item_index_by_uuid:
            self.current_index = self.item_index_by_uuid[latest_uuid]
            return
        try:
            idx = int(latest.get("current_item_index", 0))
        except Exception:
            idx = 0
        if 0 <= idx < len(self.items):
            self.current_index = idx
            return
        try:
            page_idx = int(latest.get("current_page_index", 0))
        except Exception:
            page_idx = 0
        candidate = self._item_index_for_page(page_idx)
        if candidate is not None:
            self.current_index = candidate

    # Reused pattern from margin__descent_editor_pyqt.py::_load_session
    def _load_session(self) -> None:
        data = load_json(self.session_path)
        if not data:
            return
        page_last = data.get("page_last_item_uuid", {})
        if isinstance(page_last, dict):
            for k, v in page_last.items():
                try:
                    pidx = int(k)
                except Exception:
                    continue
                uuid_text = str(v or "").strip()
                if uuid_text:
                    self.page_last_item_uuid[pidx] = uuid_text

        self._session_page_dropdown_text = str(data.get("page_dropdown_text", "")).strip()
        self._session_main_splitter_state_b64 = str(data.get("main_splitter_state", "")).strip()
        self._session_center_splitter_state_b64 = str(data.get("center_splitter_state", "")).strip()
        sig_payload = {
            "version": int(data.get("version", 1)),
            "current_page_index": int(data.get("current_page_index", 0)),
            "current_item_index": int(data.get("current_item_index", 0)),
            "current_item_uuid": str(data.get("current_item_uuid", "")),
            "page_dropdown_text": self._session_page_dropdown_text,
            "page_last_item_uuid": {str(k): str(v) for k, v in (page_last if isinstance(page_last, dict) else {}).items()},
            "main_splitter_state": self._session_main_splitter_state_b64,
            "center_splitter_state": self._session_center_splitter_state_b64,
        }
        self._last_session_payload_signature = json.dumps(sig_payload, ensure_ascii=False, sort_keys=True)
        current_uuid = str(data.get("current_item_uuid", "")).strip()
        if current_uuid and current_uuid in self.item_index_by_uuid:
            self.current_index = self.item_index_by_uuid[current_uuid]
            return
        try:
            idx = int(data.get("current_item_index", 0))
        except Exception:
            idx = 0
        if 0 <= idx < len(self.items):
            self.current_index = idx
            return
        try:
            page_idx = int(data.get("current_page_index", 0))
        except Exception:
            page_idx = 0
        candidate = self._item_index_for_page(page_idx)
        if candidate is not None:
            self.current_index = candidate

    # Reused pattern from margin__descent_editor_pyqt.py::_save_session
    def _save_session(self) -> None:
        if not self.items:
            return
        item = self.items[self.current_index]
        page_dropdown_text = ""
        if hasattr(self, "combo_page"):
            page_dropdown_text = str(self.combo_page.currentText() or "")
        main_splitter_state = ""
        center_splitter_state = ""
        if hasattr(self, "main_splitter"):
            main_splitter_state = qbytearray_to_b64_text(self.main_splitter.saveState())
        if hasattr(self, "center_splitter"):
            center_splitter_state = qbytearray_to_b64_text(self.center_splitter.saveState())
        payload = {
            "version": 1,
            "current_page_index": int(item.get("page_index", 0)),
            "current_item_index": int(self.current_index),
            "current_item_uuid": str(item.get("item_uuid", "")),
            "page_dropdown_text": page_dropdown_text,
            "page_last_item_uuid": {str(k): str(v) for k, v in self.page_last_item_uuid.items()},
            "main_splitter_state": main_splitter_state,
            "center_splitter_state": center_splitter_state,
        }
        signature = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if signature == self._last_session_payload_signature:
            return
        payload["saved_at"] = now_iso()
        save_json(self.session_path, payload)
        self._last_session_payload_signature = signature
        self._session_layout_dirty = False

    def _has_text_input_focus(self) -> bool:
        return self._focused_text_input_owner() is not None

    def _estimate_pixmap_bytes(self, pixmap: QPixmap) -> int:
        if pixmap.isNull():
            return 0
        width = max(1, int(pixmap.width()))
        height = max(1, int(pixmap.height()))
        depth = max(1, int(pixmap.depth()))
        return int(width * height * depth // 8)

    def _cache_get(self, cache: OrderedDict, key: str) -> Optional[QPixmap]:
        if key not in cache:
            return None
        value, _size = cache[key]
        cache.move_to_end(key)
        return value

    def _cache_put(
        self,
        cache: OrderedDict,
        key: str,
        value: QPixmap,
        limit: int,
        max_bytes: int,
        cache_bytes_attr: str,
    ) -> None:
        size = self._estimate_pixmap_bytes(value)
        current_bytes = int(getattr(self, cache_bytes_attr, 0))
        if key in cache:
            _old_pix, old_size = cache.pop(key)
            current_bytes = max(0, current_bytes - int(old_size))
        cache[key] = (value, size)
        current_bytes += size
        cache.move_to_end(key)
        while cache and (len(cache) > limit or current_bytes > max_bytes):
            _old_key, (_old_pix, old_size) = cache.popitem(last=False)
            current_bytes = max(0, current_bytes - int(old_size))
        setattr(self, cache_bytes_attr, current_bytes)

    def _resolve_path(self, path_value: str) -> str:
        path_value = str(path_value or "").strip()
        if not path_value:
            return ""
        if os.path.isabs(path_value) and os.path.isfile(path_value):
            return path_value

        clean_path = path_value.replace("\\", "/")
        inside_work = ""
        if "/work/" in clean_path:
            inside_work = clean_path.split("/work/", 1)[-1]
        else:
            inside_work = clean_path.lstrip("/")

        candidates: List[str] = []
        if inside_work:
            candidates.append(os.path.join(self.work_dir, os.path.normpath(inside_work)))
        base_name = os.path.basename(inside_work or clean_path)
        if base_name:
            candidates.append(os.path.join(self.work_dir, "image", base_name))
            candidates.append(os.path.join(self.work_dir, "crops", base_name))

        seen = set()
        for cand in candidates:
            norm = os.path.abspath(cand)
            if norm in seen:
                continue
            seen.add(norm)
            if os.path.isfile(norm):
                return norm

        if os.path.isfile(path_value):
            return os.path.abspath(path_value)
        return ""

    def _get_page_pixmap(self, item: Dict) -> QPixmap:
        source_path = self._resolve_path(str(item.get("source_path", "")))
        if not source_path:
            return QPixmap()
        cached = self._cache_get(self.page_cache, source_path)
        if cached is not None:
            return cached
        pix = QPixmap(source_path)
        self._cache_put(
            self.page_cache,
            source_path,
            pix,
            self.page_cache_limit,
            self.page_cache_mb_limit * 1024 * 1024,
            "page_cache_bytes",
        )
        return pix

    def _get_crop_pixmap(self, item: Dict, page_pixmap: QPixmap) -> QPixmap:
        crop_path = self._resolve_path(str(item.get("crop_path", "")))
        if crop_path:
            cached = self._cache_get(self.crop_cache, crop_path)
            if cached is not None:
                return cached
            pix = QPixmap(crop_path)
            self._cache_put(
                self.crop_cache,
                crop_path,
                pix,
                self.crop_cache_limit,
                self.crop_cache_mb_limit * 1024 * 1024,
                "crop_cache_bytes",
            )
            return pix

        bbox = item.get("bbox_xyxy", [])
        if not page_pixmap.isNull() and isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            x1, y1, x2, y2 = [int(v) for v in bbox]
            if x2 > x1 and y2 > y1:
                key = f"fallback:{item.get('item_uuid', '')}:{x1}:{y1}:{x2}:{y2}"
                cached = self._cache_get(self.crop_cache, key)
                if cached is not None:
                    return cached
                crop = page_pixmap.copy(x1, y1, x2 - x1, y2 - y1)
                self._cache_put(
                    self.crop_cache,
                    key,
                    crop,
                    self.crop_cache_limit,
                    self.crop_cache_mb_limit * 1024 * 1024,
                    "crop_cache_bytes",
                )
                return crop
        return QPixmap()

    def _read_form_payload(self) -> Dict:
        fallback_hint = 1
        if self.items:
            fallback_hint = int(self.items[self.current_index].get("item_index", 0)) + 1
        return {
            "source": self.edit_source.toPlainText(),
            "target": self.edit_target.toPlainText(),
            "annotation": self.edit_annotation.toPlainText(),
            "reading_order_hint": normalize_reading_order_hint(
                self.items[self.current_index].get("reading_order_hint", fallback_hint) if self.items else fallback_hint,
                fallback_hint,
            ),
        }

    def _on_form_changed(self) -> None:
        if self._updating_ui or not self.items:
            return
        item = self.items[self.current_index]
        curr_sig = payload_signature(self._read_form_payload())
        base_sig = payload_signature(editable_payload_from_item(item))
        self.dirty = curr_sig != base_sig
        self._schedule_markdown_preview_update()

    def _show_current_item(self) -> None:
        if not self.items:
            return
        self.current_index = max(0, min(len(self.items) - 1, self.current_index))
        item = self.items[self.current_index]
        item_uuid = str(item.get("item_uuid", ""))
        item_changed = item_uuid != self._last_shown_item_uuid

        if item_changed:
            self._updating_ui = True
            self.lbl_meta.setText(
                f"uuid: {item.get('item_uuid', '-')}\n"
                f"page_id: {item.get('page_id', '-')}\n"
                f"page_index/item_index: {item.get('page_index', '-')}/{item.get('item_index', '-')}\n"
                f"reading_order_hint: {item.get('reading_order_hint', '-')}\n"
                f"source_item_id: {item.get('source_item_id', '-')}"
            )
            self._set_plain_text_if_changed(self.edit_source, str(item.get("source", "")), "edit_source", force=True)
            self._set_plain_text_if_changed(self.edit_target, str(item.get("target", "")), "edit_target", force=True)
            self._set_plain_text_if_changed(self.edit_annotation, str(item.get("annotation", "")), "edit_annotation", force=True)
            self._updating_ui = False
            self._last_shown_item_uuid = item_uuid

        page_pix = self._get_page_pixmap(item)
        self.page_view.set_page_pixmap(page_pix)
        page_items = self._items_for_current_page(item)
        self.page_view.set_page_annotations(page_items, str(item.get("item_uuid", "")))

        crop_pix = self._get_crop_pixmap(item, page_pix)
        self.crop_view.set_crop_pixmap(crop_pix)

        self.status_panel.set_item_progress(self.current_index + 1, len(self.items))
        self.page_last_item_uuid[int(item.get("page_index", 0))] = str(item.get("item_uuid", ""))
        self.dirty = False
        self._save_session()
        self._sync_markdown_editor_with_state(force_reset=False, include_live_current=True)
        self._sync_markdown_selection_to_current_item()
        self._update_page_nav_ui()

    def _append_record(self, action: str, item: Dict, payload: Dict) -> None:
        if action not in ALLOWED_ACTIONS:
            raise ValueError(f"unsupported action: {action}")
        signature = list(payload_signature(payload))
        rec = {
            "timestamp": now_iso(),
            "action": action,
            "item_uuid": str(item.get("item_uuid", "")),
            "page_id": str(item.get("page_id", "")),
            "page_index": int(item.get("page_index", 0)),
            "item_index": int(item.get("item_index", 0)),
            "payload": payload,
            "signature": signature,
        }
        os.makedirs(self.work_dir, exist_ok=True)
        with open(self.records_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n")

    def _save_latest_state(self, current_item_uuid: str) -> None:
        payload = {
            "version": 1,
            "updated_at": now_iso(),
            "current_item_uuid": current_item_uuid,
            "items": self.latest_state_items,
        }
        save_json(self.latest_state_path, payload)

    def _flush_current(self, action: str, force_record: bool = False) -> bool:
        if not self.items:
            return False
        item = self.items[self.current_index]
        form_payload = self._read_form_payload()
        old_payload = editable_payload_from_item(item)
        changed = payload_signature(form_payload) != payload_signature(old_payload)

        if action == "autosave" and not self.dirty and not changed and not self.markdown_state_dirty and not force_record:
            return False

        if changed:
            item.update(form_payload)
            item["updated_at"] = now_iso()
            self.dirty = False
        elif not item.get("updated_at"):
            item["updated_at"] = now_iso()

        should_record = changed or self.markdown_state_dirty or force_record or action == "manual_save"
        if action == "autosave":
            should_record = changed or self.markdown_state_dirty

        if should_record:
            payload = editable_payload_from_item(item)
            item_uuid = str(item.get("item_uuid", "")).strip()
            if item_uuid:
                self.latest_state_items[item_uuid] = payload
            self._append_record(action, item, payload)
            self._save_latest_state(str(item.get("item_uuid", "")))
            self._save_markdown_snapshot()
            self._save_session()
            self.dirty = False
            self.markdown_state_dirty = False

            ts = datetime.now().strftime("%H:%M:%S")
            if action == "autosave":
                self.status_panel.set_auto_saved(ts)
            elif action in {"manual_save", "close_flush"}:
                self.status_panel.set_manual_saved(ts)
        return should_record

    def _on_autosave_timer(self) -> None:
        if self.dirty:
            self._flush_current("autosave", force_record=False)

    def on_manual_save(self) -> None:
        self._flush_current("manual_save", force_record=True)

    def go_next(self) -> None:
        if self.current_index >= len(self.items) - 1:
            return
        self._flush_current("navigate_next", force_record=True)
        self.current_index += 1
        self._show_current_item()

    def go_prev(self) -> None:
        if self.current_index <= 0:
            return
        self._flush_current("navigate_prev", force_record=True)
        self.current_index -= 1
        self._show_current_item()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()

        # Global markdown reorder shortcut (works even if main focus is not the list),
        # but only consumes the event when an actual move occurs.
        if mods & Qt.ShiftModifier:
            if key in (Qt.Key_Up, Qt.Key_8) and (key != Qt.Key_8 or (mods & Qt.KeypadModifier)):
                if self.markdown_view._move_current_row_by_step(-1):
                    self.markdown_view.setFocus()
                    event.accept()
                    return
            if key in (Qt.Key_Down, Qt.Key_2) and (key != Qt.Key_2 or (mods & Qt.KeypadModifier)):
                if self.markdown_view._move_current_row_by_step(1):
                    self.markdown_view.setFocus()
                    event.accept()
                    return

        if self._has_text_input_focus():
            super().keyPressEvent(event)
            return

        if key == Qt.Key_Left:
            self.go_prev()
            event.accept()
            return
        if key == Qt.Key_Right:
            self.go_next()
            event.accept()
            return
        # Numpad navigation (with KeypadModifier): 4/6/8/2 -> left/right/up/down
        if (mods & Qt.KeypadModifier) and not (mods & Qt.ShiftModifier):
            if key in (Qt.Key_4, Qt.Key_8):
                self.go_prev()
                event.accept()
                return
            if key in (Qt.Key_6, Qt.Key_2):
                self.go_next()
                event.accept()
                return
        if not (mods & (Qt.AltModifier | Qt.ShiftModifier)) and key in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Up):
            self._active_image_view().zoom(1.15)
            event.accept()
            return
        if not (mods & (Qt.AltModifier | Qt.ShiftModifier)) and key in (Qt.Key_Minus, Qt.Key_Down):
            self._active_image_view().zoom(1 / 1.15)
            event.accept()
            return
        if (mods & Qt.ControlModifier) and key == Qt.Key_0:
            self._active_image_view().reset_zoom()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.KeyPress:
            mods = event.modifiers()
            key = event.key()
            if mods & Qt.ShiftModifier:
                if key in (Qt.Key_Up, Qt.Key_8) and (key != Qt.Key_8 or (mods & Qt.KeypadModifier)):
                    if self.markdown_view._move_current_row_by_step(-1):
                        self.markdown_view.setFocus()
                        event.accept()
                        return True
                if key in (Qt.Key_Down, Qt.Key_2) and (key != Qt.Key_2 or (mods & Qt.KeypadModifier)):
                    if self.markdown_view._move_current_row_by_step(1):
                        self.markdown_view.setFocus()
                        event.accept()
                        return True

        if event.type() == QEvent.InputMethod:
            if hasattr(event, "preeditString") and event.preeditString():
                self._ime_composing_obj_ids.add(id(obj))
            else:
                self._ime_composing_obj_ids.discard(id(obj))
        return False

    def _has_unsaved_changes(self) -> bool:
        return bool(self.dirty or self.markdown_state_dirty or self.custom_blocks_dirty)

    def closeEvent(self, event) -> None:
        choice = None
        if self._has_unsaved_changes():
            choice = QMessageBox.warning(
                self,
                "종료 확인",
                "저장하지 않은 변경사항이 있습니다.\n저장하지 않고 종료하시겠습니까?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if choice == QMessageBox.Cancel:
                event.ignore()
                return
            if choice == QMessageBox.Save:
                try:
                    if not self._close_flushed:
                        self._flush_current("close_flush", force_record=True)
                        self._close_flushed = True
                except Exception as exc:
                    QMessageBox.warning(self, "Close Error", f"Failed to save before close:\n{exc}")
                    event.ignore()
                    return
        try:
            if not self._close_flushed and choice != QMessageBox.Discard:
                self._flush_current("close_flush", force_record=True)
                self._close_flushed = True
            self._save_session()
            if hasattr(self, "auto_save_timer"):
                self.auto_save_timer.stop()
            self.page_cache.clear()
            self.crop_cache.clear()
            self.page_cache_bytes = 0
            self.crop_cache_bytes = 0
        except Exception as exc:
            QMessageBox.warning(self, "Close Error", f"Failed to flush state on close:\n{exc}")
        super().closeEvent(event)


def parse_args() -> argparse.Namespace:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="OCR translation review tool (PySide6)")
    parser.add_argument(
        "--work-dir",
        default=os.path.join(script_dir, DEFAULT_WORK_DIRNAME),
        help="Working directory containing review_items/latest_state/records/session",
    )
    parser.add_argument(
        "--review-items",
        default="",
        help="Optional custom review_items.json path",
    )
    return parser.parse_args()


def main() -> None:
    if sys.platform == "win32":
        # Keep stable HiDPI defaults on Windows.
        os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
        os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"

    args = parse_args()
    work_dir = os.path.abspath(args.work_dir)
    review_items_path = os.path.abspath(args.review_items) if args.review_items else None
    app = QApplication(sys.argv)

    if sys.platform == "win32":
        # Apply a stable Korean-capable UI font on Windows.
        app.setStyle("Fusion")
        app.setFont(QFont("Malgun Gothic", 10))

    try:
        win = ReviewToolWindow(work_dir=work_dir, review_items_path=review_items_path)
    except Exception as exc:
        QMessageBox.critical(None, "Startup Error", str(exc))
        raise SystemExit(1) from exc
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
