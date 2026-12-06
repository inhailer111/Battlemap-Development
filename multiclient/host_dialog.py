"""DM Multi-Client Host Control Panel (Start/Stop, Password, Join URLs, Connected Player Permissions)."""
import webbrowser
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from map_canvas.canvas_items import TokenItem
from multiclient.protocol import detect_lan_ip, generate_password


class MultiClientHostDialog(QDialog):
    """Non-modal DM dashboard for hosting and managing remote web browser Player Screens."""

    def __init__(self, bridge, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.setWindowTitle("InfinityGrid — Multi-Client Web Host")
        self.resize(680, 460)
        self.setWindowFlag(Qt.Window, True)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        # ---- Server Controls Group
        srv_box = QGroupBox("Web Player Screen Host")
        form = QFormLayout(srv_box)

        status_row = QHBoxLayout()
        self.status_lbl = QLabel("● Stopped")
        self.status_lbl.setStyleSheet("color:#94a3b8; font-weight:bold;")
        self.btn_toggle = QPushButton("Start Host Server")
        self.btn_toggle.setStyleSheet("background:#2563eb; color:#fff; font-weight:bold; padding:5px 14px;")
        self.btn_toggle.clicked.connect(self._toggle_server)
        status_row.addWidget(self.status_lbl, 1)
        status_row.addWidget(self.btn_toggle)
        form.addRow("Status", status_row)

        cfg_row = QHBoxLayout()
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(bridge.port)
        self.pass_edit = QLineEdit(bridge.password)
        self.pass_edit.setPlaceholderText("Optional session password")
        self.pass_edit.editingFinished.connect(lambda: self.bridge.set_password(self.pass_edit.text()))
        btn_regen = QPushButton("New Code")
        btn_regen.clicked.connect(self._regen_password)
        cfg_row.addWidget(QLabel("Port:"))
        cfg_row.addWidget(self.port_spin)
        cfg_row.addSpacing(10)
        cfg_row.addWidget(QLabel("Password:"))
        cfg_row.addWidget(self.pass_edit, 1)
        cfg_row.addWidget(btn_regen)
        form.addRow("Connection", cfg_row)

        url_row = QHBoxLayout()
        self.url_edit = QLineEdit()
        self.url_edit.setReadOnly(True)
        btn_copy = QPushButton("Copy Link")
        btn_copy.clicked.connect(self._copy_url)
        btn_invite = QPushButton("Copy Invite")
        btn_invite.setToolTip("Copy Join URL + Session Password together")
        btn_invite.clicked.connect(self._copy_invite)
        btn_open = QPushButton("Open in Browser")
        btn_open.clicked.connect(self._open_local)
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(btn_copy)
        url_row.addWidget(btn_invite)
        url_row.addWidget(btn_open)
        form.addRow("Join URL", url_row)

        tip = QLabel(
            "Players on your Wi-Fi can open the Join URL in any browser. "
            "For remote players worldwide, point Cloudflare Tunnel / Tailscale / ngrok at localhost:<port>."
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#94a3b8; font-size:11px;")
        form.addRow(tip)
        root.addWidget(srv_box)

        # ---- Connected Players & Permissions Table
        pl_box = QGroupBox("Connected Remote Players")
        pl_lay = QVBoxLayout(pl_box)

        bulk_row = QHBoxLayout()
        for lbl, kwargs in (
            ("Allow All Move", {"can_move_token": True}),
            ("Allow All Doors", {"can_toggle_doors": True}),
            ("Allow All Chalk", {"can_draw_chalk": True}),
            ("Lock View-Only", {"can_move_token": False, "can_toggle_doors": False, "can_draw_chalk": False}),
        ):
            bb = QPushButton(lbl)
            bb.clicked.connect(lambda _=False, kw=kwargs: self.bridge.server.update_all_permissions(**kw))
            bulk_row.addWidget(bb)
        bulk_row.addStretch(1)
        pl_lay.addLayout(bulk_row)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Player", "Address", "Assigned Token", "Move", "Doors", "Chalk", "Dice", "Action"])
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        for col in (3, 4, 5, 6, 7):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        pl_lay.addWidget(self.table)
        root.addWidget(pl_box, 1)

        bridge.clientsChanged.connect(self.refresh_clients)
        bridge.serverStateChanged.connect(self._refresh_server_ui)
        self._refresh_server_ui(bridge.is_running)
        self.refresh_clients()

    def _toggle_server(self):
        if self.bridge.is_running:
            self.bridge.stop()
            return
        try:
            self.bridge.start(port=self.port_spin.value(), password=self.pass_edit.text().strip())
        except OSError as ex:
            QMessageBox.warning(self, "Could Not Start Server", f"Port {self.port_spin.value()} failed:\n{ex}")

    def _regen_password(self):
        pw = generate_password(6)
        self.pass_edit.setText(pw)
        self.bridge.set_password(pw)

    def _copy_url(self):
        txt = self.url_edit.text().strip()
        if txt:
            QApplication.clipboard().setText(txt)

    def _copy_invite(self):
        url = self.url_edit.text().strip()
        pw = self.pass_edit.text().strip()
        msg = f"Join InfinityGrid Tabletop: {url}  |  Code: {pw}" if pw else f"Join InfinityGrid Tabletop: {url}"
        QApplication.clipboard().setText(msg)

    def _open_local(self):
        if not self.bridge.is_running:
            self._toggle_server()
        if self.bridge.is_running:
            webbrowser.open(f"http://127.0.0.1:{self.bridge.port}")

    def _refresh_server_ui(self, running: bool):
        self.port_spin.setEnabled(not running)
        if running:
            ip = detect_lan_ip()
            self.status_lbl.setText(f"● Live on port {self.bridge.port}")
            self.status_lbl.setStyleSheet("color:#4ade80; font-weight:bold;")
            self.btn_toggle.setText("Stop Host Server")
            self.btn_toggle.setStyleSheet("background:#dc2626; color:#fff; font-weight:bold; padding:5px 14px;")
            self.url_edit.setText(f"http://{ip}:{self.bridge.port}")
        else:
            self.status_lbl.setText("● Stopped")
            self.status_lbl.setStyleSheet("color:#94a3b8; font-weight:bold;")
            self.btn_toggle.setText("Start Host Server")
            self.btn_toggle.setStyleSheet("background:#2563eb; color:#fff; font-weight:bold; padding:5px 14px;")
            self.url_edit.setText(f"http://{detect_lan_ip()}:{self.port_spin.value()}")

    def refresh_clients(self):
        clients = self.bridge.server.list_clients()
        player_toks = [
            it for it in self.bridge.main.scene.items()
            if isinstance(it, TokenItem) and it.player
        ]
        self.table.setRowCount(len(clients))
        for r, cl in enumerate(clients):
            cid = cl["client_id"]
            self.table.setItem(r, 0, QTableWidgetItem(cl["name"]))
            self.table.setItem(r, 1, QTableWidgetItem(cl["remote_addr"]))

            combo = QComboBox()
            combo.addItem("Any Token", "")
            for tok in player_toks:
                combo.addItem(tok.name or tok.initials, str(id(tok)))
            owned = cl.get("owned_tokens") or []
            if owned:
                idx = combo.findData(owned[0])
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            combo.currentIndexChanged.connect(
                lambda _i, c=cid, cb=combo: self.bridge.server.update_permissions(
                    c, owned_tokens=([cb.currentData()] if cb.currentData() else [])
                )
            )
            self.table.setCellWidget(r, 2, combo)

            for col, key in ((3, "can_move_token"), (4, "can_toggle_doors"), (5, "can_draw_chalk"), (6, "can_roll_dice")):
                wrap = QWidget()
                wl = QHBoxLayout(wrap)
                wl.setContentsMargins(0, 0, 0, 0)
                wl.setAlignment(Qt.AlignCenter)
                chk = QCheckBox()
                chk.setChecked(bool(cl.get(key, False)))
                chk.toggled.connect(
                    lambda checked, c=cid, k=key: self.bridge.server.update_permissions(c, **{k: checked})
                )
                wl.addWidget(chk)
                self.table.setCellWidget(r, col, wrap)

            btn_kick = QPushButton("Kick")
            btn_kick.clicked.connect(lambda _=False, c=cid: self.bridge.server.kick_client(c))
            self.table.setCellWidget(r, 7, btn_kick)
