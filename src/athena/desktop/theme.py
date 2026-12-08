from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    """Color tokens matching Athena's Research Intelligence Workbench design."""

    name: str
    accent: str
    primary: str
    on_primary: str
    primary_container: str
    on_primary_container: str
    secondary: str
    background: str
    surface: str
    surface_lowest: str
    surface_low: str
    surface_container: str
    surface_high: str
    surface_variant: str
    on_surface: str
    on_surface_variant: str
    outline: str
    outline_variant: str
    success: str
    warning: str
    error: str
    error_container: str


LIGHT_PALETTE = ThemePalette(
    name="light",
    accent="#D97707",
    primary="#5E1700",
    on_primary="#FFFFFF",
    primary_container="#7C2D12",
    on_primary_container="#FFFFFF",
    secondary="#904D00",
    background="#FAF9F7",
    surface="#FAF9F7",
    surface_lowest="#FFFFFF",
    surface_low="#F4F3F1",
    surface_container="#EFEEEC",
    surface_high="#E9E8E6",
    surface_variant="#F9DCD4",
    on_surface="#1A1C1B",
    on_surface_variant="#55423D",
    outline="#89726C",
    outline_variant="#DCC1B9",
    success="#147236",
    warning="#8C5805",
    error="#BA1A1A",
    error_container="#FFDAD6",
)

DARK_PALETTE = ThemePalette(
    name="dark",
    accent="#D97707",
    primary="#C3C0FF",
    on_primary="#1D00A5",
    primary_container="#4F46E5",
    on_primary_container="#DAD7FF",
    secondary="#ADC6FF",
    background="#111318",
    surface="#111318",
    surface_lowest="#0C0E13",
    surface_low="#171A21",
    surface_container="#1C2029",
    surface_high="#252A35",
    surface_variant="#2A303C",
    on_surface="#E2E2E9",
    on_surface_variant="#9CA3AF",
    outline="#6B7280",
    outline_variant="#2A303C",
    success="#22C55E",
    warning="#F59E0B",
    error="#FFB4AB",
    error_container="#93000A",
)


def get_palette(mode: str = "light") -> ThemePalette:
    """Return LIGHT_PALETTE or DARK_PALETTE for the requested mode."""
    return DARK_PALETTE if mode.strip().lower() == "dark" else LIGHT_PALETTE


def build_workbench_stylesheet(mode: str = "light") -> str:
    """Build the global PySide6 QSS stylesheet for the Athena workbench."""
    p = get_palette(mode)
    return f"""
    QMainWindow, QWidget {{
        background-color: {p.surface};
        color: {p.on_surface};
        font-family: "Geist", "Inter", "Segoe UI", "Ubuntu", sans-serif;
        font-size: 13px;
    }}

    QSplitter::handle {{
        background-color: {p.outline_variant};
    }}
    QSplitter::handle:horizontal {{
        width: 1px;
    }}
    QSplitter::handle:vertical {{
        height: 1px;
    }}

    #TitleBar {{
        background-color: {p.surface_lowest};
        border-bottom: 1px solid {p.outline_variant};
    }}
    #StatusBar {{
        background-color: {p.surface_lowest};
        border-top: 1px solid {p.outline_variant};
    }}
    #LeftSidebar {{
        background-color: {p.surface_low};
        border-right: 1px solid {p.outline_variant};
    }}
    #RightAssistant {{
        background-color: {p.surface_low};
        border-left: 1px solid {p.outline_variant};
    }}
    #BottomPanel {{
        background-color: {p.surface_lowest};
        border-top: 1px solid {p.outline_variant};
    }}
    #WorkspaceTabBar {{
        background-color: {p.surface_low};
        border-bottom: 1px solid {p.outline_variant};
    }}

    QFrame#Card {{
        background-color: {p.surface_container};
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
    }}
    QFrame#Card:hover {{
        border: 1px solid {p.accent};
    }}
    QFrame#SurfaceCard {{
        background-color: {p.surface_lowest};
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
    }}

    QLabel {{
        background-color: transparent;
    }}
    QLabel[role="muted"] {{
        color: {p.on_surface_variant};
        font-size: 12px;
    }}
    QLabel[role="mono"] {{
        font-family: "Geist Mono", "JetBrains Mono", "Monospace", monospace;
        font-size: 12px;
        color: {p.on_surface_variant};
    }}
    QLabel[role="sectionHeader"] {{
        font-weight: 600;
        font-size: 14px;
        color: {p.on_surface};
    }}
    QLabel[role="pageTitle"] {{
        font-weight: 600;
        font-size: 22px;
        color: {p.on_surface};
    }}
    QLabel[role="eyebrow"] {{
        font-size: 11px;
        font-weight: 600;
        color: {p.on_surface_variant};
        letter-spacing: 0.5px;
    }}
    QLabel[role="badge"] {{
        padding: 2px 8px;
        border-radius: 4px;
        background-color: {p.surface_container};
        border: 1px solid {p.outline_variant};
        font-family: "Geist Mono", "Monospace", monospace;
        font-size: 11px;
        color: {p.on_surface_variant};
    }}

    QPushButton {{
        background-color: {p.surface_container};
        color: {p.on_surface};
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
        padding: 5px 12px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {p.surface_high};
        border-color: {p.accent};
    }}
    QPushButton:disabled {{
        opacity: 0.55;
        color: {p.on_surface_variant};
    }}
    QPushButton[variant="primary"] {{
        background-color: {p.primary_container};
        color: {p.on_primary_container};
        border: 1px solid {p.primary_container};
        font-weight: 600;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: {p.primary};
        border-color: {p.primary};
    }}
    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {p.on_surface_variant};
        padding: 4px 8px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {p.surface_high};
        color: {p.on_surface};
    }}
    QPushButton[variant="ghost"][checked="true"] {{
        background-color: {p.surface_high};
        color: {p.on_surface};
        border-color: {p.outline_variant};
    }}
    QPushButton[variant="chip"] {{
        background-color: {p.surface_variant};
        color: {p.primary};
        border: 1px solid {p.outline_variant};
        border-radius: 4px;
        padding: 3px 8px;
        font-family: "Geist Mono", "Monospace", monospace;
        font-size: 11px;
    }}
    QPushButton[variant="chip"]:hover {{
        border-color: {p.accent};
    }}
    QPushButton[variant="wsTab"] {{
        background-color: transparent;
        color: {p.on_surface_variant};
        border: none;
        border-bottom: 2px solid transparent;
        border-radius: 0px;
        padding: 6px 12px;
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton[variant="wsTab"]:hover {{
        color: {p.on_surface};
    }}
    QPushButton[variant="wsTab"][active="true"] {{
        background-color: {p.surface};
        color: {p.on_surface};
        border-bottom: 2px solid {p.accent};
        font-weight: 600;
    }}

    QLineEdit, QComboBox, QSpinBox {{
        background-color: {p.surface_lowest};
        color: {p.on_surface};
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
        padding: 5px 8px;
        min-height: 20px;
    }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{
        border: 1px solid {p.accent};
    }}

    QPlainTextEdit {{
        background-color: {p.surface_lowest};
        color: {p.on_surface};
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
        padding: 6px;
        selection-background-color: {p.primary_container};
        selection-color: {p.on_primary_container};
    }}

    QTreeWidget {{
        background-color: {p.surface_lowest};
        color: {p.on_surface};
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
        padding: 4px;
        outline: none;
    }}
    QTreeWidget::item {{
        padding: 3px 4px;
        border-radius: 4px;
    }}
    QTreeWidget::item:hover {{
        background-color: {p.surface_container};
    }}
    QTreeWidget::item:selected {{
        background-color: {p.surface_variant};
        color: {p.on_surface};
    }}

    QHeaderView::section {{
        background-color: {p.surface_low};
        color: {p.on_surface_variant};
        border: none;
        border-bottom: 1px solid {p.outline_variant};
        padding: 4px 6px;
        font-size: 11px;
        font-weight: 600;
    }}

    QTabWidget::pane {{
        border: none;
        background-color: {p.surface_lowest};
    }}
    QTabBar::tab {{
        background-color: {p.surface_low};
        color: {p.on_surface_variant};
        padding: 6px 12px;
        border: none;
        border-bottom: 2px solid transparent;
        font-size: 12px;
        font-weight: 500;
    }}
    QTabBar::tab:hover {{
        color: {p.on_surface};
    }}
    QTabBar::tab:selected {{
        color: {p.on_surface};
        background-color: {p.surface_lowest};
        border-bottom: 2px solid {p.accent};
        font-weight: 600;
    }}

    QScrollArea {{
        border: 1px solid {p.outline_variant};
        border-radius: 6px;
        background-color: {p.surface_lowest};
    }}

    #ApprovalWidget {{
        background-color: {p.surface_variant};
        border: 1px solid {p.accent};
        border-radius: 6px;
        padding: 8px;
    }}
    """
