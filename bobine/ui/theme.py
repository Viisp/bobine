"""Tokens et feuille de style. Neutres graphite, un seul accent (vermillon), identique à Flow Local et GrabBox."""


class C:
    bg = "#141414"
    side = "#0f0f0f"
    surface = "#1a1a1a"
    raised = "#232323"
    hover = "#2b2b2b"
    line = "#2a2a2a"
    line2 = "#383838"
    t1 = "#ececec"
    t2 = "#a3a3a3"
    t3 = "#8f8f8f"         # le plus sombre des gris lisibles (contraste 4,9 à 5,7 selon le fond)
    accent = "#f2542d"
    on_accent = "#141414"


SANS = '"Segoe UI Variable Text", "Segoe UI"'
MONO = '"Cascadia Mono", Consolas'

QSS = f"""
* {{ font-family: {SANS}; font-size: 14px; color: {C.t1}; outline: 0; }}
QMainWindow, QWidget#root {{ background: {C.bg}; }}
QToolTip {{ background: {C.raised}; color: {C.t1}; border: 1px solid {C.line2}; padding: 4px 8px; }}

QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 22px; font-weight: 600; }}
QLabel#h2 {{ font-size: 14px; font-weight: 500; }}
QLabel#muted {{ color: {C.t2}; }}
QLabel#faint {{ color: {C.t3}; font-size: 12px; }}
QLabel#mono {{ font-family: {MONO}; font-size: 12px; color: {C.t2}; }}
QLabel#err {{ color: {C.accent}; font-size: 12px; }}

QWidget#sidebar {{ background: {C.side}; border-right: 1px solid {C.line}; }}
QFrame#card {{ background: {C.surface}; border: 1px solid {C.line}; border-radius: 5px; }}
QFrame#divider {{ background: {C.line}; border: 0; }}

QPushButton {{ border: 1px solid transparent; border-radius: 5px; padding: 0 14px; min-height: 36px; }}
QPushButton[compact="true"] {{ min-height: 30px; padding: 0 12px; }}
QPushButton#primary {{ background: {C.t1}; color: {C.on_accent}; font-weight: 500; }}
QPushButton#primary:hover {{ background: #ffffff; }}
QPushButton#primary:pressed {{ background: {C.t2}; }}
QPushButton#secondary {{ background: {C.raised}; border: 1px solid {C.line2}; }}
QPushButton#secondary:hover {{ background: {C.hover}; }}
QPushButton#ghost {{ background: transparent; color: {C.t2}; }}
QPushButton#ghost:hover {{ background: {C.raised}; color: {C.t1}; }}
QPushButton#danger {{ background: transparent; color: {C.accent}; }}
QPushButton#danger:hover {{ background: {C.raised}; }}
QPushButton:focus {{ border: 1px solid {C.t1}; }}
QPushButton:disabled {{ color: {C.t3}; }}

QPushButton#nav {{ background: transparent; color: {C.t2}; text-align: left; padding: 0 12px;
    min-height: 36px; border-radius: 5px; border: 1px solid transparent; }}
QPushButton#nav:hover {{ background: {C.surface}; color: {C.t1}; }}
QPushButton#nav:checked {{ background: {C.raised}; color: {C.t1}; border: 1px solid {C.line2}; }}

QComboBox {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 5px;
    padding: 0 32px 0 12px; min-height: 36px; }}
QComboBox:hover {{ background: {C.hover}; }}
QComboBox:focus {{ border: 1px solid {C.t1}; }}
QComboBox::drop-down {{ border: 0; width: 0; }}
QComboBox QAbstractItemView {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 5px;
    padding: 4px; selection-background-color: {C.hover}; selection-color: {C.t1}; outline: 0; }}
QComboBox QAbstractItemView::item {{ min-height: 32px; padding: 0 8px; border-radius: 3px; }}

QPlainTextEdit {{ background: {C.bg}; border: 1px solid {C.line2}; border-radius: 5px; padding: 8px 10px;
    selection-background-color: {C.hover}; }}
QPlainTextEdit:focus {{ border: 1px solid {C.t1}; }}
QLineEdit {{ background: {C.bg}; border: 1px solid {C.line2}; border-radius: 5px; padding: 0 10px; min-height: 34px;
    selection-background-color: {C.line2}; }}
QLineEdit:focus {{ border: 1px solid {C.t1}; }}
QCheckBox {{ spacing: 10px; }}

QScrollArea {{ background: transparent; border: 0; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C.line2}; border-radius: 3px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {C.t3}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {C.line2}; border-radius: 3px; min-width: 32px; }}
QScrollBar::handle:horizontal:hover {{ background: {C.t3}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; width: 0; background: none; }}

QLabel#key {{ background: #0a0a0a; border: 1px solid {C.line2}; border-radius: 5px; padding: 5px 12px;
    font-family: {MONO}; font-size: 12px; color: {C.t1}; }}
QLabel#thumb {{ background: {C.bg}; border: 1px solid {C.line}; border-radius: 3px; }}
QFrame#bar {{ background: {C.surface}; border: 1px solid {C.line2}; border-radius: 5px; }}
QPushButton#tool {{ background: transparent; border: 1px solid transparent; border-radius: 5px; min-height: 30px;
    min-width: 30px; max-width: 30px; max-height: 30px; padding: 0; }}
QPushButton#tool:hover {{ background: {C.raised}; }}
QPushButton#tool:checked {{ background: {C.raised}; border: 1px solid {C.line2}; }}
QFrame#vsep {{ background: {C.line2}; border: 0; min-width: 1px; max-width: 1px; }}
QFrame#hsep {{ background: {C.line2}; border: 0; min-height: 1px; max-height: 1px; }}

QMenu {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 5px; padding: 4px; }}
QMenu::item {{ padding: 8px 16px; border-radius: 3px; }}
QMenu::item:selected {{ background: {C.hover}; }}
QMenu::separator {{ height: 1px; background: {C.line}; margin: 4px 8px; }}
"""
