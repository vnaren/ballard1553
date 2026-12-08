import sys
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QPushButton,
    QFrame,
    QMessageBox,
)
from PySide6.QtCore import Qt

from mil1553_controller import Mil1553Controller
from health_analog_gui import HealthCheckWindow
from sine_wave_gui_ICD import SineWaveWindow


class HomeWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MIL-STD-1553 Tester v1.0")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        self.controller = Mil1553Controller()
        self.health_window = None
        self.sine_window = None

        self._init_ui()
        self._apply_styles()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # --- Top Header Bar ---
        header = QFrame()
        header.setObjectName("headerBar")
        header.setFixedHeight(76)

        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 10, 20, 10)
        header_layout.setSpacing(14)

        title_label = QLabel("MIL-STD-1553\nTester v1.0")
        title_label.setObjectName("titleLabel")
        header_layout.addWidget(title_label)

        header_layout.addSpacing(20)

        # RT Address (00 to 30)
        rt_label = QLabel("RT Address:")
        rt_label.setObjectName("headerText")
        self.rt_combo = QComboBox()
        self.rt_combo.addItems([f"{i:02d}" for i in range(31)])
        self.rt_combo.setCurrentText("05")
        self.rt_combo.setFixedSize(85, 34)
        self.rt_combo.currentTextChanged.connect(self._on_config_changed)
        header_layout.addWidget(rt_label)
        header_layout.addWidget(self.rt_combo)

        # Sub Address (01 to 30)
        sa_label = QLabel("Sub Address:")
        sa_label.setObjectName("headerText")
        self.sa_combo = QComboBox()
        self.sa_combo.addItems([f"{i:02d}" for i in range(1, 31)])
        self.sa_combo.setCurrentText("10")
        self.sa_combo.setFixedSize(85, 34)
        self.sa_combo.currentTextChanged.connect(self._on_config_changed)
        header_layout.addWidget(sa_label)
        header_layout.addWidget(self.sa_combo)

        # Device Number (Card 0, 1, 2, 3)
        dev_label = QLabel("Device Number:")
        dev_label.setObjectName("headerText")
        self.dev_combo = QComboBox()
        self.dev_combo.addItem("Device 0", 0)
        self.dev_combo.addItem("Device 1", 1)
        self.dev_combo.addItem("Device 2", 2)
        self.dev_combo.addItem("Device 3", 3)
        self.dev_combo.setCurrentIndex(0)
        self.dev_combo.setFixedSize(120, 34)
        header_layout.addWidget(dev_label)
        header_layout.addWidget(self.dev_combo)

        header_layout.addSpacing(12)

        # Connect Button
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("connectBtn")
        self.connect_btn.setFixedSize(120, 34)
        self.connect_btn.clicked.connect(self.toggle_connection)
        header_layout.addWidget(self.connect_btn)

        # Status LED (Red = Disconnected, Green = Connected)
        self.status_led = QLabel()
        self.status_led.setFixedSize(18, 18)
        self._set_led_status(False)
        header_layout.addWidget(self.status_led)

        header_layout.addStretch()
        main_layout.addWidget(header)

        # --- Center Content Area ---
        center_area = QFrame()
        center_area.setObjectName("centerArea")
        center_layout = QVBoxLayout(center_area)
        center_layout.addStretch()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(24)
        btn_row.addStretch()

        self.health_btn = QPushButton("HEALTH CHECK/ANALOG")
        self.health_btn.setObjectName("primaryBtn")
        self.health_btn.setFixedSize(280, 52)
        self.health_btn.clicked.connect(self.open_health_check)
        btn_row.addWidget(self.health_btn)

        self.sine_btn = QPushButton("SINE WAVE GENERATOR")
        self.sine_btn.setObjectName("primaryBtn")
        self.sine_btn.setFixedSize(280, 52)
        self.sine_btn.clicked.connect(self.open_sine_wave)
        btn_row.addWidget(self.sine_btn)

        btn_row.addStretch()
        center_layout.addLayout(btn_row)
        center_layout.addStretch()
        main_layout.addWidget(center_area, stretch=1)

        # --- Bottom Footer Bar ---
        footer = QFrame()
        footer.setObjectName("footerBar")
        footer.setFixedHeight(28)
        main_layout.addWidget(footer)

    def _set_led_status(self, connected: bool):
        color = "#22c55e" if connected else "#ef4444"
        self.status_led.setStyleSheet(
            f"background-color: {color}; border-radius: 9px; border: 1px solid #0f172a;"
        )

    def _on_config_changed(self):
        """Keep RT and Sub-Address synced if changed while already connected."""
        self.controller.set_config(
            cardnum=self.dev_combo.currentData(),
            rt_addr=int(self.rt_combo.currentText()),
            sub_addr=int(self.sa_combo.currentText()),
        )

    def toggle_connection(self):
        if not self.controller.is_connected:
            cardnum = self.dev_combo.currentData()
            rt_addr = int(self.rt_combo.currentText())
            sub_addr = int(self.sa_combo.currentText())

            try:
                self.controller.connect(cardnum, rt_addr, sub_addr)
                self._set_led_status(True)
                self.connect_btn.setText("Disconnect")
                self.dev_combo.setEnabled(False)
            except Exception as e:
                self._set_led_status(False)
                QMessageBox.critical(self, "Connection Error", str(e))
        else:
            self.controller.disconnect()
            self._set_led_status(False)
            self.connect_btn.setText("Connect")
            self.dev_combo.setEnabled(True)

    def open_health_check(self):
        if self.health_window is None:
            self.health_window = HealthCheckWindow(self.controller)
        self.health_window.show()

        # Fit cleanly inside the available screen area (above the taskbar)
        screen = QApplication.primaryScreen().availableGeometry()
        frame_w = self.health_window.frameGeometry().width() - self.health_window.geometry().width()
        frame_h = self.health_window.frameGeometry().height() - self.health_window.geometry().height()
        self.health_window.move(screen.x(), screen.y())
        self.health_window.resize(screen.width() - frame_w, screen.height() - frame_h)

        self.health_window.raise_()
        self.health_window.activateWindow()

    def open_sine_wave(self):
        if self.sine_window is None:
            self.sine_window = SineWaveWindow(self.controller)
        self.sine_window.show()

        # Fit cleanly inside the available screen area (above the taskbar)
        screen = QApplication.primaryScreen().availableGeometry()
        frame_w = self.sine_window.frameGeometry().width() - self.sine_window.geometry().width()
        frame_h = self.sine_window.frameGeometry().height() - self.sine_window.geometry().height()
        self.sine_window.move(screen.x(), screen.y())
        self.sine_window.resize(screen.width() - frame_w, screen.height() - frame_h)

        self.sine_window.raise_()
        self.sine_window.activateWindow()

    def closeEvent(self, event):
        """Safely close child windows and the 1553 card when the Home Page exits."""
        if self.sine_window is not None and self.sine_window.isVisible():
            self.sine_window.close()
        if self.health_window is not None and self.health_window.isVisible():
            self.health_window.close()
        self.controller.disconnect()
        event.accept()

    def _apply_styles(self):
        self.setStyleSheet("""
            QWidget {
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 14px;
            }
            QFrame#headerBar, QFrame#footerBar {
                background-color: #152538;
            }
            QLabel#titleLabel {
                color: #ffffff;
                font-size: 16px;
                font-weight: bold;
                background-color: transparent;
            }
            QLabel#headerText {
                color: #e2e8f0;
                font-size: 14px;
                background-color: transparent;
            }
            QComboBox {
                background-color: #ffffff;
                color: #111827;
                border: 1px solid #cbd5e1;
                border-radius: 4px;
                padding: 4px 8px;
            }
            QPushButton#connectBtn {
                background-color: #ffffff;
                color: #111827;
                font-weight: 600;
                border: none;
                border-radius: 4px;
            }
            QPushButton#connectBtn:hover {
                background-color: #e2e8f0;
            }
            QFrame#centerArea {
                background-color: #ffffff;
            }
            QPushButton#primaryBtn {
                background-color: #1565c0;
                color: #ffffff;
                font-size: 16px;
                font-weight: bold;
                border: none;
                border-radius: 6px;
            }
            QPushButton#primaryBtn:hover {
                background-color: #0d47a1;
            }
        """)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = HomeWindow()
    window.show()

    # Fit cleanly inside the available screen area (above the taskbar)
    screen = app.primaryScreen().availableGeometry()
    frame_w = window.frameGeometry().width() - window.geometry().width()
    frame_h = window.frameGeometry().height() - window.geometry().height()
    window.move(screen.x(), screen.y())
    window.resize(screen.width() - frame_w, screen.height() - frame_h)

    sys.exit(app.exec())