"""WYSIWYG QGraphicsView canvas editor for VisualTFT DrawPage pages."""

from __future__ import annotations

from PIL import Image
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap, QWheelEvent
from PyQt6.QtWidgets import (
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
)

from visualtft_linux.core.hmi_protocol import parse_rgb_str
from visualtft_linux.core.icon_codec import load_any_image_frames
from visualtft_linux.core.project import DrawPage, VisualTFTProject, WidgetItem, resolve_project_path
from visualtft_linux.simulator.window import pil_to_qpixmap

HANDLE_SIZE = 10


class WidgetGraphicsItem(QGraphicsObject):
    """Interactive draggable & resizable VisualTFT widget on the WYSIWYG canvas."""

    geometry_changed = pyqtSignal(object)  # emits WidgetItem

    def __init__(
        self,
        project: VisualTFTProject,
        widget_item: WidgetItem,
        show_overlays: bool = True,
        pixmap_loader=None,
    ) -> None:
        super().__init__()
        self.project = project
        self.widget_item = widget_item
        self.show_overlays = show_overlays
        self._pixmap_loader = pixmap_loader
        self._resizing = False
        self._resize_start_pos = QPointF()
        self._resize_start_size = (widget_item.width, widget_item.height)

        self.setPos(widget_item.x, widget_item.y)
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, max(4, self.widget_item.width), max(4, self.widget_item.height))

    def _resize_handle_rect(self) -> QRectF:
        w, h = self.widget_item.width, self.widget_item.height
        return QRectF(w - HANDLE_SIZE, h - HANDLE_SIZE, HANDLE_SIZE, HANDLE_SIZE)

    def _font_for(self, font_id: int) -> QFont:
        f = self.project.font_config.get_font(font_id)
        px = f.height if f else 18
        qf = QFont("WenQuanYi Micro Hei")
        qf.setPixelSize(max(8, px))
        return qf

    def paint(self, painter: QPainter, option, widget=None) -> None:
        it = self.widget_item
        rect = self.boundingRect()
        t = it.widget_type

        if t == "image":
            pix = self._pixmap_loader(it.get_str("url"), it.width, it.height) if self._pixmap_loader else None
            if pix:
                painter.drawPixmap(0, 0, pix)
            else:
                painter.fillRect(rect, QColor(71, 85, 105, 140))
                painter.setPen(QColor(226, 232, 240))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Image: {it.name}")

        elif t == "animation":
            pix = self._pixmap_loader(it.get_str("frame_list"), it.width, it.height) if self._pixmap_loader else None
            if pix:
                painter.drawPixmap(0, 0, pix)
            else:
                painter.fillRect(rect, QColor(147, 51, 234, 90))
                painter.setPen(QColor(243, 232, 255))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Icon/Anim: {it.name}")

        elif t == "button":
            u = it.get_str("url_up") or it.get_str("url_down")
            pix = self._pixmap_loader(u, it.width, it.height) if (u and self._pixmap_loader) else None
            if pix:
                painter.drawPixmap(0, 0, pix)
            elif self.show_overlays:
                painter.fillRect(rect, QColor(37, 99, 235, 38))

        elif t == "text":
            if it.get_int("show_bk", 0) == 1:
                r, g, b = parse_rgb_str(it.get_str("bk_color"), (0, 0, 0))
                painter.fillRect(rect, QColor(r, g, b))
            r, g, b = parse_rgb_str(it.get_str("fore_color"), (255, 255, 255))
            painter.setPen(QColor(r, g, b))
            painter.setFont(self._font_for(it.get_int("font", 10)))
            painter.drawText(rect, self._qt_align(it), it.get_str("text", ""))

        elif t == "text_display":
            if it.get_int("show_bkg_style", 0) == 1:
                r, g, b = parse_rgb_str(it.get_str("bkg_color"), (0, 255, 0))
                painter.fillRect(rect, QColor(r, g, b))
            elif self.show_overlays:
                painter.fillRect(rect, QColor(16, 185, 129, 28))
            r, g, b = parse_rgb_str(it.get_str("fore_color"), (255, 255, 255))
            painter.setPen(QColor(r, g, b))
            painter.setFont(self._font_for(it.get_int("font", 10)))
            txt = it.get_str("text", "") or f"[{it.name}]"
            painter.drawText(rect, self._qt_align(it), txt)

        elif t == "rtc":
            if self.show_overlays:
                painter.fillRect(rect, QColor(245, 158, 11, 35))
            r, g, b = parse_rgb_str(it.get_str("fore_color"), (255, 255, 255))
            painter.setPen(QColor(r, g, b))
            painter.setFont(self._font_for(it.get_int("font", 14)))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "2026-12-09 12:30:00")

        elif t == "menu":
            br, bg, bb = parse_rgb_str(it.get_str("bk_color"), (192, 192, 192))
            fr, fg, fb = parse_rgb_str(it.get_str("fore_color"), (0, 0, 255))
            painter.fillRect(rect, QColor(br, bg, bb, 180))
            painter.setPen(QColor(fr, fg, fb))
            painter.setFont(self._font_for(it.get_int("font", 10)))
            opts = [o for o in it.get_str("options", "").split(";") if o][:5]
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "\n".join(opts) or "Menu")

        # Overlay outline & ID badge
        if self.show_overlays or self.isSelected():
            color_map = {
                "button": QColor(56, 189, 248, 210),
                "text_display": QColor(52, 211, 153, 210),
                "text": QColor(251, 191, 36, 190),
                "image": QColor(148, 163, 184, 180),
                "animation": QColor(192, 132, 252, 210),
                "rtc": QColor(251, 146, 60, 210),
                "menu": QColor(244, 114, 182, 210),
            }
            pen_color = QColor(250, 204, 21) if self.isSelected() else color_map.get(t, QColor(200, 200, 200))
            pen = QPen(pen_color, 2 if self.isSelected() else 1, Qt.PenStyle.SolidLine if self.isSelected() else Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(rect)

            if self.isSelected():
                painter.fillRect(self._resize_handle_rect(), QColor(250, 204, 21))
                badge = f"#{it.control_id} {it.name}"
                painter.fillRect(QRectF(0, 0, min(rect.width(), 140), 16), QColor(15, 23, 42, 210))
                painter.setPen(QColor(250, 204, 21))
                bf = QFont("Sans", 8)
                painter.setFont(bf)
                painter.drawText(QRectF(3, 0, 136, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, badge)

    @staticmethod
    def _qt_align(it: WidgetItem) -> Qt.AlignmentFlag:
        ah = it.get_int("text_align", 0)
        av = it.get_int("text_align_v", 1)
        h_flag = {0: Qt.AlignmentFlag.AlignLeft, 1: Qt.AlignmentFlag.AlignHCenter, 2: Qt.AlignmentFlag.AlignRight}.get(ah, Qt.AlignmentFlag.AlignLeft)
        v_flag = {0: Qt.AlignmentFlag.AlignTop, 1: Qt.AlignmentFlag.AlignVCenter, 2: Qt.AlignmentFlag.AlignBottom}.get(av, Qt.AlignmentFlag.AlignVCenter)
        return h_flag | v_flag

    def hoverMoveEvent(self, event) -> None:
        if self.isSelected() and self._resize_handle_rect().contains(event.pos()):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSelected() and self._resize_handle_rect().contains(event.pos()):
            self._resizing = True
            self._resize_start_pos = event.scenePos()
            self._resize_start_size = (self.widget_item.width, self.widget_item.height)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._resizing:
            delta = event.scenePos() - self._resize_start_pos
            self.prepareGeometryChange()
            self.widget_item.width = max(8, int(self._resize_start_size[0] + delta.x()))
            self.widget_item.height = max(8, int(self._resize_start_size[1] + delta.y()))
            self.update()
            self.geometry_changed.emit(self.widget_item)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._resizing:
            self._resizing = False
            self.geometry_changed.emit(self.widget_item)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            pos = self.pos()
            nx, ny = int(round(pos.x())), int(round(pos.y()))
            if nx != self.widget_item.x or ny != self.widget_item.y:
                self.widget_item.x = nx
                self.widget_item.y = ny
                self.geometry_changed.emit(self.widget_item)
        return super().itemChange(change, value)


class PageCanvasView(QGraphicsView):
    """Zoomable WYSIWYG editor canvas for the currently active DrawPage."""

    widget_selected = pyqtSignal(object)  # WidgetItem or None (means page selected)
    project_modified = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setBackgroundBrush(QBrush(QColor(30, 41, 59)))
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)

        self.project: VisualTFTProject | None = None
        self.page: DrawPage | None = None
        self.show_overlays: bool = True
        self._zoom: float = 1.0
        self._pixmap_cache: dict[tuple[str, int, int], QPixmap | None] = {}
        self._item_map: dict[int, WidgetGraphicsItem] = {}

        self._scene.selectionChanged.connect(self._on_selection_changed)

    def _load_pixmap(self, rel_path: str, w: int, h: int) -> QPixmap | None:
        if not self.project or not rel_path:
            return None
        key = (rel_path, w, h)
        if key in self._pixmap_cache:
            return self._pixmap_cache[key]
        p = resolve_project_path(self.project.project_dir, rel_path)
        if p is None or not p.exists():
            self._pixmap_cache[key] = None
            return None
        try:
            frames = load_any_image_frames(p)
            if not frames:
                pix = None
            else:
                fr = frames[0]
                if fr.size != (w, h):
                    fr = fr.resize((w, h), Image.Resampling.LANCZOS)
                pix = pil_to_qpixmap(fr)
        except Exception:
            pix = None
        self._pixmap_cache[key] = pix
        return pix

    def clear_cache(self) -> None:
        self._pixmap_cache.clear()

    def load_page(self, project: VisualTFTProject, page: DrawPage) -> None:
        self.project = project
        self.page = page
        self.rebuild_scene()

    def rebuild_scene(self, keep_selected_id: int | None = None) -> None:
        self._scene.blockSignals(True)
        self._scene.clear()
        self._item_map.clear()
        if not self.project or not self.page:
            self._scene.blockSignals(False)
            return

        w, h = self.page.width, self.page.height
        self._scene.setSceneRect(-24, -24, w + 48, h + 48)

        # Page frame background
        bg_rect = QGraphicsRectItem(0, 0, w, h)
        bg_rect.setPen(QPen(QColor(100, 116, 139), 2))
        if self.page.bk_transparent:
            bg_rect.setBrush(QBrush(QColor(51, 65, 85), Qt.BrushStyle.Dense4Pattern))
        else:
            r, g, b = parse_rgb_str(self.page.bk_color, (0, 0, 255))
            bg_rect.setBrush(QBrush(QColor(r, g, b)))
        bg_rect.setZValue(-100)
        self._scene.addItem(bg_rect)

        if not self.page.bk_transparent and self.page.bk_image:
            pix = self._load_pixmap(self.page.bk_image, w, h)
            if pix:
                pm_item = self._scene.addPixmap(pix)
                pm_item.setZValue(-50)

        for idx, it in enumerate(self.page.items):
            gitem = WidgetGraphicsItem(
                self.project,
                it,
                show_overlays=self.show_overlays,
                pixmap_loader=self._load_pixmap,
            )
            gitem.setZValue(idx + 1)
            gitem.geometry_changed.connect(self._on_widget_geometry_changed)
            self._scene.addItem(gitem)
            self._item_map[id(it)] = gitem
            if keep_selected_id is not None and id(it) == keep_selected_id:
                gitem.setSelected(True)

        self._scene.blockSignals(False)

    def selected_widget(self) -> WidgetItem | None:
        for gi in self._scene.selectedItems():
            if isinstance(gi, WidgetGraphicsItem):
                return gi.widget_item
        return None

    def select_widget(self, widget_item: WidgetItem | None) -> None:
        self._scene.clearSelection()
        if widget_item is not None:
            gi = self._item_map.get(id(widget_item))
            if gi:
                gi.setSelected(True)

    def set_show_overlays(self, enabled: bool) -> None:
        self.show_overlays = enabled
        sel = self.selected_widget()
        self.rebuild_scene(keep_selected_id=id(sel) if sel else None)

    def set_zoom(self, factor: float) -> None:
        self._zoom = max(0.25, min(3.0, factor))
        self.resetTransform()
        self.scale(self._zoom, self._zoom)

    def fit_page(self) -> None:
        if self.page:
            self.fitInView(QRectF(0, 0, self.page.width, self.page.height), Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            step = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.set_zoom(self._zoom * step)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        sel = self.selected_widget()
        if sel is not None and self.page is not None:
            step = 10 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1
            if event.key() == Qt.Key.Key_Left:
                sel.x -= step
            elif event.key() == Qt.Key.Key_Right:
                sel.x += step
            elif event.key() == Qt.Key.Key_Up:
                sel.y -= step
            elif event.key() == Qt.Key.Key_Down:
                sel.y += step
            elif event.key() == Qt.Key.Key_Delete:
                self.page.items.remove(sel)
                self.rebuild_scene()
                self.widget_selected.emit(None)
                self.project_modified.emit()
                return
            else:
                super().keyPressEvent(event)
                return
            gi = self._item_map.get(id(sel))
            if gi:
                gi.setPos(sel.x, sel.y)
            self.widget_selected.emit(sel)
            self.project_modified.emit()
            return
        super().keyPressEvent(event)

    def _on_selection_changed(self) -> None:
        self.widget_selected.emit(self.selected_widget())

    def _on_widget_geometry_changed(self, widget_item: WidgetItem) -> None:
        self.widget_selected.emit(widget_item)
        self.project_modified.emit()
