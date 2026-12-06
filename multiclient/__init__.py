"""Isolated Multi-Client Web Player Screen package for InfinityGrid Tabletop.

Everything for remote browser clients (HTTP/WebSocket server, password auth, permissions,
read-only state serializer, Qt bridge, DM host panel, and HTML5 Canvas frontend) lives inside
this folder so the core desktop application remains cleanly decoupled.
"""


def get_bridge(main_window):
    """Lazily attach and return a MultiClientBridge on `main_window`."""
    bridge = getattr(main_window, "_multiclient_bridge", None)
    if bridge is None:
        from multiclient.bridge import MultiClientBridge
        bridge = MultiClientBridge(main_window)
        main_window._multiclient_bridge = bridge
    return bridge


def open_host_dialog(main_window):
    """Open (or raise) the DM Multi-Client Web Host control dialog."""
    bridge = get_bridge(main_window)
    dlg = getattr(main_window, "_multiclient_dialog", None)
    if dlg is None:
        from multiclient.host_dialog import MultiClientHostDialog
        dlg = MultiClientHostDialog(bridge, parent=main_window)
        main_window._multiclient_dialog = dlg
    dlg.refresh_clients()
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


def shutdown_host(main_window):
    """Cleanly stop any running multiclient server when MainWindow closes."""
    bridge = getattr(main_window, "_multiclient_bridge", None)
    if bridge is not None:
        bridge.stop()
