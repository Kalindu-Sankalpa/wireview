"""Semantic colors shared by native GTK controls and plot surfaces."""
from dataclasses import dataclass


_DARK = {
    "background": "#0a0a0a", "surface": "#111111", "muted": "#a3a3a3",
    "foreground": "#fafafa", "secondary": "#1c1c1c", "hover": "#262626",
    "border": "#2b2b2b", "input": "#383838", "selection": "#343434",
    "primary": "#fafafa", "primary_text": "#171717", "ring": "#a3a3a3",
    "outline": "#4c4c4c",
}
_LIGHT = {
    "background": "#fafafa", "surface": "#ffffff", "muted": "#626262",
    "foreground": "#171717", "secondary": "#f4f4f4", "hover": "#eeeeee",
    "border": "#e3e3e3", "input": "#d4d4d4", "selection": "#ffffff",
    "primary": "#171717", "primary_text": "#fafafa", "ring": "#737373",
    "outline": "#c8c8c8",
}


_CSS = """
window, dialog { background: @wv_background; color: @wv_foreground; font-family: Sans; }
headerbar.topbar { background: @wv_surface; color: @wv_foreground;
                  border-bottom: 1px solid @wv_border; padding: 8px 12px; box-shadow: none; }
.brand { color: @wv_foreground; font-size: 17px; font-weight: 750; letter-spacing: -.4px; }
.muted, .subtitle, .chip, .state-badge { color: @wv_muted; }
.subtitle, .chip { font-size: 12px; }
.heading { font-size: 24px; font-weight: 750; letter-spacing: -.65px; }
.connection { background: @wv_surface; color: @wv_muted; border: 1px solid @wv_border;
              border-radius: 7px; padding: 3px 8px; font-size: 11px; font-weight: 700; }
.connection.online { color: @wv_primary_text; background: @wv_primary; border-color: @wv_primary; }
.content { padding: 14px 20px; }
.content.map-expanded { padding: 6px 10px; }
.content.map-expanded .card { padding: 8px; border: 0; }
.card { background: @wv_surface; border: 1px solid @wv_border; border-radius: 12px; padding: 14px; }
.settings-row { padding: 9px 0; }
.settings-divider { border-top: 1px solid @wv_border; }
switch { background: @wv_secondary; border: 1px solid @wv_input; box-shadow: none; }
switch:checked { background: @wv_primary; border-color: @wv_primary; }
switch slider { background: @wv_muted; border: 0; box-shadow: none; }
switch:checked slider { background: @wv_primary_text; }
switch:focus-visible { outline: 2px solid @wv_ring; outline-offset: 2px; }
switch:disabled { opacity: .45; }
.traffic-toolbar { padding: 1px 0 10px; border-bottom: 1px solid @wv_border; }
.tab-rail { background: @wv_secondary; border-radius: 9px; }
.traffic-footer { background: @wv_surface; border-top: 1px solid @wv_border; padding: 12px 20px; }
.total { font-size: 23px; font-weight: 750; letter-spacing: -.55px; }
.direction-value { font-size: 17px; font-weight: 700; }
.summary-network { padding-left: 16px; border-left: 1px solid @wv_border; }
progressbar trough, progressbar progress {
    min-width: 0; margin: 0; padding: 0; border: 0; border-radius: 999px;
}
progressbar trough { background: @wv_secondary; }
progressbar progress { background: @wv_ring; }
.summary-network progressbar trough, .summary-network progressbar progress { min-height: 5px; }
.metric { font-size: 24px; font-weight: 750; }
.section { font-size: 16px; font-weight: 700; }
.status, .accent, .download, .state-badge.blocked { color: @wv_foreground; font-weight: 650; }
.upload { color: @wv_muted; font-weight: 650; }
row, list { background: transparent; color: @wv_foreground; }
row { border-bottom: 1px solid @wv_border; }
row:hover { background: @wv_secondary; }
list row image { color: @wv_foreground; }
.table-heading { padding: 8px 13px; border: 1px solid @wv_border;
                 border-radius: 8px; background: @wv_secondary; }
.data-table { border: 1px solid @wv_border; border-radius: 10px; background: @wv_surface; }
.data-table row:last-child { border-bottom: none; }
.app-row { padding: 10px 12px; }
.row-title { font-weight: 700; }
.state-badge { font-size: 11px; }
.table-row { padding: 7px 8px; }
.breakdown { padding-right: 6px; }
.legend { color: @wv_muted; font-size: 12px; }
entry, searchentry, spinbutton {
    background: @wv_surface; color: @wv_foreground; border: 1px solid @wv_input;
    border-radius: 7px; box-shadow: none;
}
entry:focus-within, searchentry:focus-within, spinbutton:focus-within {
    border-color: @wv_ring; box-shadow: 0 0 0 2px alpha(@wv_ring, .25);
}
button, dropdown > button {
    min-height: 28px; border-radius: 7px; background: @wv_surface; color: @wv_foreground;
    border: 1px solid @wv_input; box-shadow: none; font-weight: 600; padding: 5px 10px;
}
button:hover, dropdown > button:hover { background: @wv_hover; }
button:checked { color: @wv_foreground; background: @wv_secondary; border-color: @wv_ring; }
button:focus-visible, dropdown > button:focus-visible {
    outline: 2px solid @wv_ring; outline-offset: 1px;
}
button:disabled { opacity: .48; }
headerbar.topbar windowcontrols > button {
    min-height: 28px; min-width: 28px; padding: 0; border: 0; background: transparent;
}
headerbar.topbar windowcontrols > button > image {
    background: transparent; color: @wv_muted; border: 0; box-shadow: none;
}
headerbar.topbar windowcontrols > button:hover { background: @wv_hover; }
button.rail-tab { background: transparent; color: @wv_muted; border: 0;
                  padding: 4px 10px; box-shadow: none; }
button.rail-tab:hover { color: @wv_foreground; background: @wv_hover; }
button.rail-tab:checked { color: @wv_foreground; background: transparent; }
button.settings-button:checked { background: @wv_selection; border-color: @wv_outline; }
button.suggested-action { background: @wv_primary; color: @wv_primary_text;
                          border-color: @wv_primary; }
button.suggested-action:hover { background: alpha(@wv_primary, .85); }
button.destructive-action { border-color: @wv_outline; color: @wv_foreground; }
button.destructive-action:hover { background: @wv_secondary; border-color: @wv_ring; }
.traffic-footer scale slider { background: @wv_primary; border-color: @wv_ring; }
.traffic-footer scale trough { background: @wv_secondary; border-color: @wv_border; }
.traffic-footer scale highlight { background: @wv_ring; }
popover contents, tooltip.background {
    background: @wv_surface; color: @wv_foreground; border: 1px solid @wv_border;
    border-radius: 9px;
}
popover list row:selected { background: @wv_secondary; color: @wv_foreground; }
popover list, popover list row { color: @wv_foreground; }
"""


_MOTION_CSS = """
button, row, entry, searchentry, spinbutton, dropdown > button, switch, switch slider {
    transition: color 160ms ease-out, background-color 160ms ease-out,
                border-color 160ms ease-out, box-shadow 160ms ease-out;
}
"""


def theme_css(light, motion=True):
    tokens = _LIGHT if light else _DARK
    declarations = "".join(f"@define-color wv_{key} {value};\n" for key, value in tokens.items())
    return declarations + _CSS + (_MOTION_CSS if motion else "")


@dataclass(frozen=True)
class DrawPalette:
    ink: float
    rule: float
    download: float
    upload: float
    ocean: float
    land: float
    track: float
    marker: float
    tab: float
    tab_border: float


_DARK_PLOT = DrawPalette(.64, .18, .95, .62, .055, .24, .065, .84, .204, .30)
_LIGHT_PLOT = DrawPalette(.39, .87, .12, .39, .95, .77, .96, .24, 1., .84)


def draw_palette(light):
    return _LIGHT_PLOT if light else _DARK_PLOT


def gray(value):
    return (value, value, value)
