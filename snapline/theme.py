"""One focused visual system: light, calm, high-contrast."""

from __future__ import annotations

from PySide6.QtGui import QFont

PALETTE = {
    "bg": "#F3F5F9",
    "surface": "#FFFFFF",
    "surface_2": "#F2F5FA",
    "surface_3": "#E6EBF3",
    "text": "#111827",
    "text_2": "#485365",
    "muted": "#7A8698",
    "border": "#DCE3EE",
    "border_strong": "#C7D1E0",
    "accent": "#3B5BFF",
    "accent_hover": "#2D4CEB",
    "accent_press": "#2340D4",
    "accent_soft": "#E9EEFF",
    "accent_soft_2": "#DCE4FF",
    "accent_text": "#2542D8",
    "record": "#F04452",
    "record_hover": "#DF3342",
    "record_soft": "#FFE9EB",
    "success": "#0E9F6E",
    "success_soft": "#E2F7EF",
    "canvas": "#090C12",
    "shadow": (10, 16, 32, 57),
    "scrim": (8, 12, 22, 122),
}


def get_palette() -> dict:
    return PALETTE


def build_stylesheet() -> str:
    p = PALETTE
    return f"""
    * {{
        font-family: "Segoe UI", sans-serif;
        font-size: 13px;
        color: {p['text']};
        outline: none;
    }}
    QWidget {{ background: transparent; }}
    QLabel {{ background: transparent; }}
    QToolTip {{
        background-color: {p['surface']};
        color: {p['text']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        padding: 6px 9px;
        font-size: 12px;
    }}
    QLabel#Muted {{ color: {p['muted']}; font-size: 12px; }}
    QLabel#Secondary {{ color: {p['text_2']}; font-size: 12.5px; }}
    QLabel#ModalTitle {{ color: {p['text']}; font-size: 19px; font-weight: 700; }}
    QLabel#ModalSubtitle {{ color: {p['text_2']}; font-size: 12.5px; }}
    QFrame#WindowCard {{
        background-color: {p['bg']};
        border: 1px solid {p['border']};
        border-radius: 18px;
    }}
    QFrame#WindowCard[maximized="true"] {{ border-radius: 0px; border: none; }}
    QFrame#SurfaceCard {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 16px;
    }}
    QFrame#InsetCard {{
        background-color: {p['surface_2']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    QFrame#ModalPanel {{
        background-color: {p['surface']};
        border: 1px solid {p['border_strong']};
        border-radius: 18px;
    }}
    QPushButton {{
        border: none;
        background: transparent;
        padding: 9px 14px;
        border-radius: 10px;
        font-size: 13px;
        font-weight: 600;
        color: {p['text']};
    }}
    QPushButton[variant="primary"] {{
        background-color: {p['accent']};
        color: #FFFFFF;
        padding: 10px 18px;
    }}
    QPushButton[variant="primary"]:hover {{ background-color: {p['accent_hover']}; }}
    QPushButton[variant="primary"]:pressed {{ background-color: {p['accent_press']}; }}
    QPushButton[variant="primary"]:disabled {{ background-color: {p['surface_3']}; color: {p['muted']}; }}
    QPushButton[variant="cta"] {{
        background-color: {p['accent']};
        color: #FFFFFF;
        padding: 13px 26px;
        border-radius: 12px;
        font-size: 14px;
        font-weight: 700;
    }}
    QPushButton[variant="cta"]:hover {{ background-color: {p['accent_hover']}; }}
    QPushButton[variant="cta"]:pressed {{ background-color: {p['accent_press']}; }}
    QPushButton[variant="secondary"] {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        color: {p['text']};
    }}
    QPushButton[variant="secondary"]:hover {{ background-color: {p['surface_2']}; border-color: {p['border_strong']}; }}
    QPushButton[variant="ghost"] {{ background-color: transparent; color: {p['text_2']}; }}
    QPushButton[variant="ghost"]:hover {{ background-color: {p['surface_2']}; color: {p['text']}; }}
    QPushButton[variant="soft"] {{
        background-color: {p['surface_2']};
        border: 1px solid {p['border']};
        color: {p['text']};
        padding: 7px 12px;
        font-size: 12.5px;
    }}
    QPushButton[variant="soft"]:hover {{ background-color: {p['surface_3']}; }}
    QPushButton[variant="soft"]:disabled, QPushButton[variant="ghost"]:disabled {{ color: {p['muted']}; background-color: transparent; }}
    QPushButton[variant="danger_solid"] {{
        background-color: {p['record']};
        color: #FFFFFF;
        padding: 10px 18px;
    }}
    QPushButton[variant="danger_solid"]:hover {{ background-color: {p['record_hover']}; }}
    QProgressBar {{
        background-color: {p['surface_3']};
        border: none;
        border-radius: 4px;
        height: 9px;
        text-align: center;
        color: transparent;
    }}
    QProgressBar::chunk {{ background-color: {p['accent']}; border-radius: 4px; }}
    """


def font_px(px: float, weight: int = 400, mono: bool = False, letter_spacing: float = 0.0):
    f = QFont("Cascadia Mono" if mono else "Segoe UI")
    f.setPixelSize(max(1, int(round(px))))
    f.setWeight(QFont.Weight(weight))
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return f