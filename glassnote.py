#!/usr/bin/env python3
"""GlassNote - a transparent notepad with tabs, a highlighter, a banner
message and plenty of customization.
 
Requires PyQt6:  sudo pacman -S python-pyqt6
Run with:        python3 glassnote.py
"""
 
import json
import sys
from pathlib import Path
 
from PyQt6.QtCore import QRectF, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction, QActionGroup, QBrush, QColor, QFont, QIcon, QKeySequence,
    QPainter, QPen, QPixmap, QTextCharFormat, QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog,
    QDialogButtonBox, QFileDialog, QFontComboBox, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QPushButton,
    QSizeGrip, QSlider, QSpinBox, QTabBar, QTabWidget, QTextEdit,
    QToolButton, QVBoxLayout, QWidget,
)
 
DATA_DIR = Path.home() / ".local/share/glassnote"
NOTES_PATH = DATA_DIR / "notes.json"
OLD_NOTE_PATH = DATA_DIR / "note.txt"  # from v1, migrated automatically
 
# Every customizable setting and its default value.
DEFAULTS = {
    "bg_color": "#121218",
    "opacity": 40,
    "font_family": "",       # "" = system default
    "font_size": 13,
    "text_color": "",        # "" = automatic (readable on the background)
    "radius": 12,            # corner rounding, frameless mode only
    "border_width": 0,
    "border_color": "#ffffff",
    "banner_text": "",       # "" = banner hidden
    "banner_size": 14,
    "banner_align": "center",
    "banner_bold": True,
    "banner_color": "",      # "" = same as text color
    "hl_color": "yellow",
}
 
BG_PRESETS = {
    "Dark": (18, 18, 24),
    "Black": (0, 0, 0),
    "Midnight blue": (14, 24, 50),
    "Forest green": (16, 38, 28),
    "Plum": (40, 20, 48),
    "Light": (250, 250, 250),
    "Cream": (247, 240, 220),
    "Sky": (205, 228, 250),
}
 
# name -> (r, g, b, alpha). Translucent so text stays readable on any background.
HIGHLIGHTS = {
    "yellow": (255, 214, 10, 120),
    "green": (80, 220, 120, 110),
    "pink": (255, 100, 170, 120),
    "blue": (90, 170, 255, 120),
}
 
ALIGNS = {
    "left": Qt.AlignmentFlag.AlignLeft,
    "center": Qt.AlignmentFlag.AlignHCenter,
    "right": Qt.AlignmentFlag.AlignRight,
}
 
 
def auto_colors(bg):
    """Readable text and selection colors for a background (r, g, b)."""
    r, g, b = bg
    light = (0.299 * r + 0.587 * g + 0.114 * b) > 140
    return ("#111111", "#9ec1f0") if light else ("#f2f2f2", "#4a6fa5")
 
 
def has_bg(fmt):
    return fmt.background().style() != Qt.BrushStyle.NoBrush
 
 
def color_to_name(c):
    for name, (r, g, b, _) in HIGHLIGHTS.items():
        if (c.red(), c.green(), c.blue()) == (r, g, b):
            return name
    return "yellow"
 
 
def get_highlights(doc):
    """Return [[start, length, colorname], ...] for every highlighted run."""
    out = []
    cur = QTextCursor(doc)
    run_start, run_name = None, None
    total = doc.characterCount() - 1
    for i in range(total + 1):
        name = None
        if i < total:
            cur.setPosition(i + 1)  # charFormat() is the format of the char before the cursor
            fmt = cur.charFormat()
            if has_bg(fmt):
                name = color_to_name(fmt.background().color())
        if name != run_name:
            if run_name is not None:
                out.append([run_start, i - run_start, run_name])
            run_start, run_name = i, name
    return out
 
 
def apply_highlights(doc, highlights):
    cur = QTextCursor(doc)
    limit = doc.characterCount() - 1
    for start, length, name in highlights:
        start, end = min(start, limit), min(start + length, limit)
        if end <= start:
            continue
        fmt = QTextCharFormat()
        fmt.setBackground(QBrush(QColor(*HIGHLIGHTS.get(name, HIGHLIGHTS["yellow"]))))
        cur.setPosition(start)
        cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cur.mergeCharFormat(fmt)
 
 
class Panel(QWidget):
    """Paints the see-through background (and optional border). Only the
    background is transparent, the text stays fully opaque."""
 
    def __init__(self):
        super().__init__()
        self.rgb = (18, 18, 24)
        self.alpha = 100
        self.radius = 0
        self.border_w = 0
        self.border_color = QColor("#ffffff")
 
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*self.rgb, self.alpha))
        p.drawRoundedRect(QRectF(self.rect()), self.radius, self.radius)
        if self.border_w > 0:
            half = self.border_w / 2
            p.setPen(QPen(self.border_color, self.border_w))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half),
                              self.radius, self.radius)
 
 
class TopBar(QWidget):
    """Slim control bar. Drag it to move the window when frameless."""
 
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle:
                handle.startSystemMove()
 
 
class Banner(QLabel):
    """The message shown at the top. Double-click to edit."""
    doubleClicked = pyqtSignal()
 
    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()
 
 
class MiddleCloseBar(QTabBar):
    middleClicked = pyqtSignal(int)
 
    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton:
            i = self.tabAt(e.position().toPoint())
            if i >= 0:
                self.middleClicked.emit(i)
                return
        super().mouseReleaseEvent(e)
 
 
class TabWidget(QTabWidget):
    def __init__(self):
        super().__init__()
        self.setTabBar(MiddleCloseBar())
 
 
class NoteEdit(QTextEdit):
    def __init__(self):
        super().__init__()
        self.setAcceptRichText(False)  # paste as plain text only
        self.setFrameStyle(0)
        self.highlight_mode = False
        self.on_select = None  # called after a mouse selection in highlight mode
 
    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if self.highlight_mode and self.on_select and self.textCursor().hasSelection():
            self.on_select()
 
    def keyPressEvent(self, e):
        # Stop new typing from "inheriting" a highlight at the end of a run.
        cur = self.textCursor()
        mods = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        if e.text() and e.text().isprintable() and not (e.modifiers() & mods) \
                and not cur.hasSelection() and has_bg(cur.charFormat()):
            doc, pos = self.document(), cur.position()
            next_hl = False
            if pos < doc.characterCount() - 1:
                c2 = QTextCursor(doc)
                c2.setPosition(pos + 1)
                next_hl = has_bg(c2.charFormat())
            if not next_hl:
                fmt = QTextCharFormat()
                fmt.setBackground(QBrush(Qt.BrushStyle.NoBrush))
                self.mergeCurrentCharFormat(fmt)
        super().keyPressEvent(e)
 
 
class ColorPick(QWidget):
    """A color swatch button, optionally with an 'Auto' reset button."""
    changed = pyqtSignal(str)  # hex color, or "" for auto
 
    def __init__(self, allow_auto=False):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.value = ""
        self.btn = QPushButton()
        self.btn.setFixedWidth(70)
        self.btn.clicked.connect(self.choose)
        lay.addWidget(self.btn)
        if allow_auto:
            auto = QPushButton("Auto")
            auto.clicked.connect(lambda: self.set_value("", True))
            lay.addWidget(auto)
        lay.addStretch()
        self.refresh()
 
    def refresh(self):
        if self.value:
            self.btn.setText("")
            self.btn.setStyleSheet(f"QPushButton {{ background: {self.value}; border: 1px solid #888; }}")
        else:
            self.btn.setText("Auto")
            self.btn.setStyleSheet("QPushButton { background: #808080; color: #000; border: 1px solid #888; }")
 
    def set_value(self, v, emit=False):
        self.value = v
        self.refresh()
        if emit:
            self.changed.emit(v)
 
    def choose(self):
        c = QColorDialog.getColor(QColor(self.value or "#808080"), self, "Choose color")
        if c.isValid():
            self.set_value(c.name(), True)
 
 
class SettingsDialog(QDialog):
    """Changes apply live. OK keeps them, Cancel puts everything back."""
 
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.snapshot = dict(win.cfg)
        self._loading = False
        self.setWindowTitle("GlassNote settings")
 
        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
 
        def header(text):
            form.addRow(QLabel(f"<b>{text}</b>"))
 
        def spin(key, lo, hi, suffix=""):
            w = QSpinBox()
            w.setRange(lo, hi)
            w.setSuffix(suffix)
            w.valueChanged.connect(lambda v, k=key: self.put(k, v))
            return w
 
        def color(key, auto=False):
            w = ColorPick(allow_auto=auto)
            w.changed.connect(lambda v, k=key: self.put(k, v))
            return w
 
        header("Banner message")
        self.banner_text = QLineEdit()
        self.banner_text.setPlaceholderText("e.g. Stay focused!  (empty = hidden)")
        self.banner_text.textChanged.connect(lambda v: self.put("banner_text", v))
        form.addRow("Message", self.banner_text)
        self.banner_size = spin("banner_size", 8, 60, " pt")
        form.addRow("Size", self.banner_size)
        self.banner_align = QComboBox()
        for label, key in (("Left", "left"), ("Center", "center"), ("Right", "right")):
            self.banner_align.addItem(label, key)
        self.banner_align.currentIndexChanged.connect(
            lambda _: self.put("banner_align", self.banner_align.currentData()))
        form.addRow("Alignment", self.banner_align)
        self.banner_bold = QCheckBox("Bold")
        self.banner_bold.toggled.connect(lambda v: self.put("banner_bold", v))
        form.addRow("", self.banner_bold)
        self.banner_color = color("banner_color", auto=True)
        form.addRow("Color", self.banner_color)
 
        header("Window")
        self.bg_color = color("bg_color")
        form.addRow("Background color", self.bg_color)
        self.opacity = spin("opacity", 0, 100, " %")
        form.addRow("Background opacity", self.opacity)
        self.radius = spin("radius", 0, 40, " px")
        self.radius.setToolTip("Corner rounding (frameless mode)")
        form.addRow("Corner roundness", self.radius)
        self.border_width = spin("border_width", 0, 8, " px")
        form.addRow("Border width", self.border_width)
        self.border_color = color("border_color")
        form.addRow("Border color", self.border_color)
 
        header("Text")
        self.font_box = QFontComboBox()
        self.font_box.currentFontChanged.connect(lambda f: self.put("font_family", f.family()))
        form.addRow("Font", self.font_box)
        self.font_size = spin("font_size", 6, 72, " pt")
        form.addRow("Font size", self.font_size)
        self.text_color = color("text_color", auto=True)
        form.addRow("Text color", self.text_color)
        self.hl_color = QComboBox()
        for name, (r, g, b, _) in HIGHLIGHTS.items():
            pm = QPixmap(14, 14)
            pm.fill(QColor(r, g, b))
            self.hl_color.addItem(QIcon(pm), name.capitalize(), name)
        self.hl_color.currentIndexChanged.connect(
            lambda _: self.put("hl_color", self.hl_color.currentData()))
        form.addRow("Highlighter color", self.hl_color)
 
        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self.restore)
        root.addWidget(box)
 
        self.load()
 
    def load(self):
        c = self.win.cfg
        self._loading = True
        self.banner_text.setText(c["banner_text"])
        self.banner_size.setValue(c["banner_size"])
        self.banner_align.setCurrentIndex(max(0, self.banner_align.findData(c["banner_align"])))
        self.banner_bold.setChecked(c["banner_bold"])
        self.banner_color.set_value(c["banner_color"])
        self.bg_color.set_value(c["bg_color"])
        self.opacity.setValue(c["opacity"])
        self.radius.setValue(c["radius"])
        self.border_width.setValue(c["border_width"])
        self.border_color.set_value(c["border_color"])
        self.font_box.setCurrentFont(QFont(c["font_family"] or QApplication.font().family()))
        self.font_size.setValue(c["font_size"])
        self.text_color.set_value(c["text_color"])
        self.hl_color.setCurrentIndex(max(0, self.hl_color.findData(c["hl_color"])))
        self._loading = False
 
    def put(self, key, value):
        if self._loading:
            return
        self.win.cfg[key] = value
        self.win.apply_style()
 
    def restore(self):
        self.win.cfg.update(DEFAULTS)
        self.win.apply_style()
        self.load()
 
    def reject(self):
        self.win.cfg.clear()
        self.win.cfg.update(self.snapshot)
        self.win.apply_style()
        super().reject()
 
 
class GlassNote(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("glassnote", "glassnote")
        s = self.settings
        self.cfg = self.load_cfg()
        self.frameless = s.value("frameless", False, type=bool)
        self.on_top = s.value("on_top", False, type=bool)
 
        self.setWindowTitle("GlassNote")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(460, 520)
        if s.value("geometry"):
            self.restoreGeometry(s.value("geometry"))
 
        self.timer = QTimer(self, singleShot=True, interval=500)
        self.timer.timeout.connect(self.autosave)
 
        # --- layout ---
        self.panel = Panel()
        self.setCentralWidget(self.panel)
        root = QVBoxLayout(self.panel)
        root.setContentsMargins(10, 6, 10, 6)
        root.setSpacing(4)
 
        self.bar = TopBar()
        bar_l = QHBoxLayout(self.bar)
        bar_l.setContentsMargins(0, 0, 0, 0)
 
        self.menu_btn = QToolButton()
        self.menu_btn.setText("☰")
        self.menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        bar_l.addWidget(self.menu_btn)
 
        self.hl_action = QAction("Highlight mode", self)
        self.hl_action.setCheckable(True)
        self.hl_action.setShortcut(QKeySequence("Ctrl+Shift+M"))
        self.hl_action.toggled.connect(self.set_highlight_mode)
        self.addAction(self.hl_action)
        self.hl_btn = QToolButton()
        self.hl_btn.setDefaultAction(self.hl_action)
        self.hl_btn.setToolTip("Select text with the mouse to highlight it (Ctrl+Shift+M)")
        bar_l.addWidget(self.hl_btn)
 
        self.bar_label = QLabel("Opacity")
        bar_l.addWidget(self.bar_label)
 
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setFixedWidth(100)
        self.slider.valueChanged.connect(self.set_opacity)
        bar_l.addWidget(self.slider)
        bar_l.addStretch()
 
        self.close_btn = QToolButton()
        self.close_btn.setText("✕")
        self.close_btn.clicked.connect(self.close)
        bar_l.addWidget(self.close_btn)
        root.addWidget(self.bar)
 
        self.banner = Banner()
        self.banner.setTextFormat(Qt.TextFormat.PlainText)
        self.banner.setWordWrap(True)
        self.banner.setToolTip("Double-click to edit")
        self.banner.doubleClicked.connect(self.edit_banner)
        root.addWidget(self.banner)
 
        # --- tabs ---
        self.tabs = TabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().middleClicked.connect(lambda i: self.close_tab(self.tabs.widget(i)))
        self.tabs.tabBar().tabBarDoubleClicked.connect(self.rename_tab)
        self.tabs.currentChanged.connect(self.on_tab_changed)
        self.tabs.tabBar().tabMoved.connect(lambda *_: self.schedule_save())
 
        self.add_btn = QToolButton()
        self.add_btn.setText("+")
        self.add_btn.setToolTip("New tab (Ctrl+T)")
        self.add_btn.clicked.connect(lambda: self.new_tab())
        self.tabs.setCornerWidget(self.add_btn, Qt.Corner.TopRightCorner)
        root.addWidget(self.tabs)
 
        grip_row = QHBoxLayout()
        grip_row.addStretch()
        self.grip = QSizeGrip(self)
        grip_row.addWidget(self.grip)
        root.addLayout(grip_row)
 
        self.menu_btn.setMenu(self.build_menu())
 
        self.load_notes()
        self.apply_flags(initial=True)
        self.apply_style()
 
    # ---------- settings ----------
    def load_cfg(self):
        s = self.settings
        cfg = dict(DEFAULTS)
        if not s.value("bg_color") and s.value("theme", "") == "light":
            cfg["bg_color"] = "#fafafa"  # migrate v2 light theme
        for key, default in DEFAULTS.items():
            v = s.value(key)
            if v is None:
                continue
            if isinstance(default, bool):
                v = v in (True, "true", "True", 1, "1")
            elif isinstance(default, int):
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    continue
            else:
                v = str(v)
            cfg[key] = v
        for key in ("bg_color", "border_color"):
            if not QColor(cfg[key]).isValid():
                cfg[key] = DEFAULTS[key]
        for key in ("text_color", "banner_color"):
            if cfg[key] and not QColor(cfg[key]).isValid():
                cfg[key] = ""
        if cfg["hl_color"] not in HIGHLIGHTS:
            cfg["hl_color"] = "yellow"
        if cfg["banner_align"] not in ALIGNS:
            cfg["banner_align"] = "center"
        return cfg
 
    def bg_rgb(self):
        c = QColor(self.cfg["bg_color"])
        return (c.red(), c.green(), c.blue())
 
    def colors(self):
        """(text color, selection color) for the current settings."""
        auto_fg, sel = auto_colors(self.bg_rgb())
        return (self.cfg["text_color"] or auto_fg, sel)
 
    def open_settings(self):
        SettingsDialog(self).exec()
 
    # ---------- menu ----------
    def build_menu(self):
        m = QMenu(self)
 
        def act(menu, text, slot, shortcut=None, checkable=False, checked=False):
            a = QAction(text, self)
            if checkable:
                a.setCheckable(True)
                a.setChecked(checked)
                a.toggled.connect(slot)
            else:
                a.triggered.connect(lambda _=False: slot())
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            self.addAction(a)  # makes shortcuts work window-wide
            menu.addAction(a)
            return a
 
        act(m, "Settings…", self.open_settings, "Ctrl+,")
        act(m, "Set banner message…", self.edit_banner, "Ctrl+B")
        m.addSeparator()
 
        tabs_m = m.addMenu("Tabs")
        act(tabs_m, "New tab", self.new_tab, "Ctrl+T")
        act(tabs_m, "Rename tab…", lambda: self.rename_tab(self.tabs.currentIndex()), "F2")
        act(tabs_m, "Close tab", lambda: self.close_tab(self.tabs.currentWidget()), "Ctrl+W")
 
        hl_m = m.addMenu("Highlight")
        hl_m.addAction(self.hl_action)
        act(hl_m, "Highlight selection", self.highlight_selection, "Ctrl+H")
        act(hl_m, "Remove highlight from selection", self.remove_highlight, "Ctrl+Shift+H")
        col_m = hl_m.addMenu("Color")
        group = QActionGroup(self)
        group.setExclusive(True)
        for name, (r, g, b, _) in HIGHLIGHTS.items():
            pm = QPixmap(14, 14)
            pm.fill(QColor(r, g, b))
            a = QAction(QIcon(pm), name.capitalize(), self)
            a.setCheckable(True)
            a.setChecked(name == self.cfg["hl_color"])
            a.triggered.connect(lambda _=False, n=name: self.set_cfg("hl_color", n))
            group.addAction(a)
            col_m.addAction(a)
 
        bg_m = m.addMenu("Background color")
        for name, rgb in BG_PRESETS.items():
            pm = QPixmap(14, 14)
            pm.fill(QColor(*rgb))
            a = QAction(QIcon(pm), name, self)
            a.triggered.connect(lambda _=False, c=rgb: self.set_cfg("bg_color", QColor(*c).name()))
            bg_m.addAction(a)
        bg_m.addSeparator()
        act(bg_m, "Custom…", self.pick_bg)
 
        m.addSeparator()
        act(m, "Open file in new tab…", self.open_file, "Ctrl+O")
        act(m, "Save tab as…", self.save_as, "Ctrl+S")
        act(m, "Clear this tab", self.clear_tab, "Ctrl+N")
        m.addSeparator()
        act(m, "Bigger text", lambda: self.change_font(1), "Ctrl+=")
        act(m, "Smaller text", lambda: self.change_font(-1), "Ctrl+-")
        act(m, "Frameless", self.set_frameless, checkable=True, checked=self.frameless)
        act(m, "Always on top", self.set_on_top, checkable=True, checked=self.on_top)
        m.addSeparator()
        act(m, "Quit", self.close, "Ctrl+Q")
        return m
 
    # ---------- tabs ----------
    def editors(self):
        return [self.tabs.widget(i) for i in range(self.tabs.count())]
 
    def current_editor(self):
        return self.tabs.currentWidget()
 
    def next_title(self):
        used = {self.tabs.tabText(i) for i in range(self.tabs.count())}
        n = 1
        while f"Note {n}" in used:
            n += 1
        return f"Note {n}"
 
    def new_tab(self, title=None, text="", highlights=None, select=True):
        ed = NoteEdit()
        ed.setPlainText(text)
        if highlights:
            apply_highlights(ed.document(), highlights)
        ed.document().clearUndoRedoStacks()
        ed.highlight_mode = self.hl_action.isChecked()
        ed.on_select = self.highlight_selection
        ed.textChanged.connect(self.schedule_save)
 
        idx = self.tabs.addTab(ed, title or self.next_title())
        btn = QToolButton()
        btn.setText("×")
        btn.clicked.connect(lambda _=False, e=ed: self.close_tab(e))
        self.tabs.tabBar().setTabButton(idx, QTabBar.ButtonPosition.RightSide, btn)
 
        self.style_editor(ed)
        self.style_tab_button(btn)
        if select:
            self.tabs.setCurrentIndex(idx)
            ed.setFocus()
        self.schedule_save()
        return ed
 
    def close_tab(self, ed):
        i = self.tabs.indexOf(ed)
        if i < 0:
            return
        if self.tabs.count() == 1:  # always keep one tab
            ed.clear()
            self.tabs.setTabText(0, "Note 1")
        else:
            self.tabs.removeTab(i)
            ed.deleteLater()
        self.schedule_save()
 
    def rename_tab(self, i):
        if i < 0:
            return
        name, ok = QInputDialog.getText(self, "Rename tab", "Name:", text=self.tabs.tabText(i))
        if ok and name.strip():
            self.tabs.setTabText(i, name.strip())
            self.schedule_save()
 
    def on_tab_changed(self, _):
        ed = self.current_editor()
        if ed:
            ed.setFocus()
        self.schedule_save()
 
    # ---------- highlighting ----------
    def set_highlight_mode(self, on):
        for ed in self.editors():
            ed.highlight_mode = on
            ed.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.IBeamCursor)
 
    def _apply_bg(self, brush):
        ed = self.current_editor()
        cur = ed.textCursor()
        if not cur.hasSelection():
            return
        fmt = QTextCharFormat()
        fmt.setBackground(brush)
        cur.mergeCharFormat(fmt)
        cur.clearSelection()
        ed.setTextCursor(cur)
        self.schedule_save()
 
    def highlight_selection(self):
        self._apply_bg(QBrush(QColor(*HIGHLIGHTS[self.cfg["hl_color"]])))
 
    def remove_highlight(self):
        self._apply_bg(QBrush(Qt.BrushStyle.NoBrush))
 
    # ---------- actions ----------
    def set_cfg(self, key, value):
        self.cfg[key] = value
        self.apply_style()
 
    def set_opacity(self, v):
        self.cfg["opacity"] = v
        self.panel.alpha = int(v / 100 * 255)
        self.panel.update()
 
    def pick_bg(self):
        c = QColorDialog.getColor(QColor(self.cfg["bg_color"]), self, "Background color")
        if c.isValid():
            self.set_cfg("bg_color", c.name())
 
    def edit_banner(self):
        text, ok = QInputDialog.getText(
            self, "Banner message", "Message shown at the top (leave empty to hide):",
            text=self.cfg["banner_text"])
        if ok:
            self.set_cfg("banner_text", text.strip())
 
    def change_font(self, d):
        self.set_cfg("font_size", max(6, min(72, self.cfg["font_size"] + d)))
 
    def set_frameless(self, on):
        self.frameless = on
        self.apply_flags()
 
    def set_on_top(self, on):
        self.on_top = on
        self.apply_flags()
 
    def clear_tab(self):
        self.current_editor().clear()
 
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open text file")
        if path:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            self.new_tab(title=Path(path).name, text=text)
 
    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save tab as", "note.txt")
        if path:
            Path(path).write_text(self.current_editor().toPlainText(), encoding="utf-8")
 
    # ---------- persistence ----------
    def schedule_save(self):
        self.timer.start()
 
    def autosave(self):
        data = {
            "current": self.tabs.currentIndex(),
            "tabs": [
                {
                    "title": self.tabs.tabText(i),
                    "text": ed.toPlainText(),
                    "highlights": get_highlights(ed.document()),
                }
                for i, ed in enumerate(self.editors())
            ],
        }
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = NOTES_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(NOTES_PATH)
 
    def load_notes(self):
        loaded = False
        if NOTES_PATH.exists():
            try:
                data = json.loads(NOTES_PATH.read_text(encoding="utf-8"))
                for t in data["tabs"]:
                    self.new_tab(t.get("title"), t.get("text", ""), t.get("highlights"), select=False)
                loaded = self.tabs.count() > 0
                if loaded:
                    self.tabs.setCurrentIndex(min(int(data.get("current", 0)), self.tabs.count() - 1))
            except (OSError, ValueError, KeyError, TypeError):
                loaded = self.tabs.count() > 0
        if not loaded:
            text = ""
            if OLD_NOTE_PATH.exists():
                text = OLD_NOTE_PATH.read_text(encoding="utf-8", errors="replace")
            self.new_tab("Note 1", text, select=False)
        self.timer.stop()
 
    # ---------- appearance ----------
    def apply_flags(self, initial=False):
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, self.frameless)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.on_top)
        self.close_btn.setVisible(self.frameless)
        self.grip.setVisible(self.frameless)
        if not initial:
            self.apply_style()
            self.show()  # flag changes require re-show
 
    def make_font(self):
        f = QFont(QApplication.font())
        if self.cfg["font_family"]:
            f.setFamily(self.cfg["font_family"])
        f.setPointSize(self.cfg["font_size"])
        return f
 
    def style_editor(self, ed):
        fg, sel = self.colors()
        font = self.make_font()
        ed.setFont(font)
        ed.document().setDefaultFont(font)
        ed.setStyleSheet(
            f"QTextEdit {{ background: transparent; color: {fg}; border: none;"
            f" selection-background-color: {sel}; selection-color: {fg}; }}"
        )
 
    def style_tab_button(self, btn):
        fg = self.colors()[0]
        btn.setStyleSheet(
            f"QToolButton {{ color: {fg}; background: transparent; border: none; padding: 0 3px; }}"
            "QToolButton:hover { background: rgba(128,128,128,90); border-radius: 3px; }"
        )
 
    def apply_style(self):
        c = self.cfg
        fg = self.colors()[0]
 
        # window background / border
        self.panel.rgb = self.bg_rgb()
        self.panel.alpha = int(c["opacity"] / 100 * 255)
        self.panel.radius = c["radius"] if self.frameless else 0
        self.panel.border_w = c["border_width"]
        self.panel.border_color = QColor(c["border_color"])
        self.panel.update()
        self.slider.blockSignals(True)
        self.slider.setValue(c["opacity"])
        self.slider.blockSignals(False)
 
        # banner
        text = c["banner_text"].strip()
        self.banner.setText(text)
        self.banner.setVisible(bool(text))
        self.banner.setAlignment(ALIGNS[c["banner_align"]] | Qt.AlignmentFlag.AlignVCenter)
        family = f'font-family: "{c["font_family"]}";' if c["font_family"] else ""
        self.banner.setStyleSheet(
            f"QLabel {{ color: {c['banner_color'] or fg}; font-size: {c['banner_size']}pt;"
            f" font-weight: {'bold' if c['banner_bold'] else 'normal'}; {family}"
            " padding: 2px 4px; }"
        )
 
        # editors and tabs
        for i, ed in enumerate(self.editors()):
            self.style_editor(ed)
            b = self.tabs.tabBar().tabButton(i, QTabBar.ButtonPosition.RightSide)
            if b:
                self.style_tab_button(b)
 
        # top bar
        self.bar_label.setStyleSheet(f"color: {fg};")
        self.slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: rgba(128,128,128,120); border-radius: 2px; }"
            f"QSlider::handle:horizontal {{ background: {fg}; width: 12px; margin: -5px 0; border-radius: 6px; }}"
        )
        r, g, b, _ = HIGHLIGHTS[c["hl_color"]]
        btn = (f"QToolButton {{ color: {fg}; background: transparent; border: none; font-size: 14px; padding: 2px 6px; }}"
               "QToolButton:hover { background: rgba(128,128,128,90); border-radius: 4px; }"
               "QToolButton::menu-indicator { image: none; }")
        self.menu_btn.setStyleSheet(btn)
        self.close_btn.setStyleSheet(btn)
        self.add_btn.setStyleSheet(btn)
        self.hl_btn.setStyleSheet(
            btn + f"QToolButton:checked {{ background: rgba({r},{g},{b},150); border-radius: 4px; }}"
            f"QToolButton {{ border-bottom: 2px solid rgb({r},{g},{b}); }}"
        )
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: none; background: transparent; }"
            f"QTabBar::tab {{ background: transparent; color: {fg}; padding: 4px 8px;"
            " border: none; border-bottom: 2px solid transparent; }"
            f"QTabBar::tab:selected {{ border-bottom: 2px solid {fg}; }}"
            "QTabBar::tab:!selected { color: rgba(160,160,160,230); }"
            "QTabBar::tab:hover { background: rgba(128,128,128,70); }"
        )
 
    # ---------- shutdown ----------
    def closeEvent(self, e):
        self.timer.stop()
        self.autosave()
        s = self.settings
        s.setValue("geometry", self.saveGeometry())
        s.setValue("frameless", self.frameless)
        s.setValue("on_top", self.on_top)
        for key, value in self.cfg.items():
            s.setValue(key, value)
        super().closeEvent(e)
 
 
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("glassnote")
    app.setDesktopFileName("glassnote") 
    win = GlassNote()
    win.show()
    sys.exit(app.exec())
 
