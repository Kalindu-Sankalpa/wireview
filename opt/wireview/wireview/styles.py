"""GTK colors and component styles."""

CSS = """
window { background: #131923; color: #eef2f6; font-family: Sans; }
headerbar.topbar { background: #1b2432; color: #eef2f6; border-bottom: 1px solid #354157;
                   padding: 7px 12px; box-shadow: none; }
.brand { color: #81e8bd; font-size: 18px; font-weight: 800; letter-spacing: -.6px; }
.muted { color: #9eacbc; }
.heading { font-size: 23px; font-weight: 800; letter-spacing: -.6px; }
.connection { font-size: 11px; font-weight: 800; color: #f3c687; background: #423423;
              border-radius: 10px; padding: 3px 8px; }
.connection.online { color: #a2efd3; background: #213e3a; }
.subtitle { color: #9eacbc; font-size: 13px; }
.content { padding: 12px 18px; }
.card { background: #1b2432; border: 1px solid #354157; border-radius: 12px; padding: 12px; }
.traffic-toolbar { padding: 3px 0 8px; border-bottom: 1px solid #354157; }
.mode-switch { background: #131923; border-radius: 9px; padding: 3px; }
.traffic-footer { background: #1b2432; border-top: 1px solid #354157; padding: 12px 20px; }
.total { font-size: 22px; font-weight: 800; }
.direction-value { font-size: 17px; font-weight: 750; }
.summary-network { padding-left: 16px; border-left: 1px solid #354157; }
.summary-network progressbar trough { min-height: 5px; background: #303d50; }
.summary-network progressbar progress { min-height: 5px; background: #8e98e9; }
.metric { font-size: 24px; font-weight: 750; }
.section { font-size: 17px; font-weight: 700; }
.status { color: #f4bf79; }
.download { color: #81e8bd; font-weight: 650; }
.upload { color: #a7b4ff; font-weight: 650; }
row { background: transparent; border-bottom: 1px solid #293442; }
list { background: transparent; }
.table-heading { padding: 8px 13px; border-radius: 7px; background: #232d40; }
.data-table { border: 1px solid #344156; border-radius: 11px; background: #182130; }
.data-table row { border-bottom: 1px solid #303b4e; }
.data-table row:last-child { border-bottom: none; }
.app-row { padding: 9px 12px; }
.row-title { font-weight: 700; }
.state-badge { font-size: 11px; color: #a9b7cc; }
.state-badge.blocked { color: #ffb3ac; font-weight: 700; }
.table-row { padding: 7px 8px; }
.breakdown { padding-right: 6px; }
.chip { font-size: 12px; color: #aebad0; }
.accent { color: #b2a4ff; }
button { border-radius: 8px; min-height: 28px; }
button, row { transition: background-color 160ms ease-out, border-color 160ms ease-out; }
.traffic-footer scale slider { background: #a9bfd8; border-color: #69849f; }
.traffic-footer scale trough { background: #30415a; }
button.nav, button.mode { background: transparent; color: #b6c4d3; border: 0; box-shadow: none;
                         padding: 5px 9px; font-weight: 600; }
button.nav:checked { background: #254248; color: #a0f2da; }
button.mode:checked { background: #2c3850; color: #d9dfff; }
button.nav:hover, button.mode:hover { background: #303b4f; }
button.suggested-action { background: #78ddb0; color: #12271f; }
button.destructive-action { color: #ffabab; }
"""

LIGHT_CSS = """
window { background: #f5f5f0; color: #1b283a; }
headerbar.topbar, .traffic-footer { background: #fffefa; border-color: #c9d2dc; color: #1b283a; }
.traffic-toolbar, .summary-network { border-color: #d4ddeb; }
.mode-switch { background: #ecedf2; }
.summary-network progressbar trough { background: #e2e7ef; }
.summary-network progressbar progress { background: #6659a6; }
.brand, .download { color: #006858; }
.muted, .subtitle, .chip { color: #4d6078; }
.upload, .accent { color: #5744a3; }
.card { background: #fff; border-color: #d4ddeb; }
.connection { background: #f6e9d1; color: #805523; }
.connection.online { background: #d7ece4; color: #125944; }
.table-heading { background: #e8edf4; }
.data-table { background: #fffefa; border-color: #c9d2dc; }
.data-table row { border-color: #d4ddeb; }
.state-badge { color: #4e6079; }
.state-badge.blocked { color: #8d3225; }
list, list row, list row image, popover contents { color: #1b283a; }
popover contents { background: #fffefa; border-color: #c9d2dc; }
entry, searchentry, spinbutton {
    background: #fffefa; color: #1b283a; border-color: #aebdce; box-shadow: none;
}
button { background: #f5f6f8; color: #263956; border-color: #b6c4d3; box-shadow: none; }
button:hover { background: #e9edf3; }
button:checked { background: #dfe8f2; color: #263956; }
button.nav, button.mode { color: #35465c; }
button.nav:hover, button.mode:hover { background: #e2e7ef; }
button.nav:checked { background: #d4e8e4; color: #145054; }
button.mode:checked { background: #dadff1; color: #303c70; }
button.destructive-action { background: #f8e9e5; color: #8d3225; border-color: #dfa796; }
button.destructive-action:hover { background: #f3d8d0; }
button.suggested-action { background: #d4e9df; color: #174d3b; border-color: #9ecbb9; }
.traffic-footer scale slider { background: #fff; border-color: #667c9a; }
.traffic-footer scale trough { background: #c9d5e4; }
.status { color: #8d3225; }
row { border-color: #d4ddeb; }
"""
