import math
import multiprocessing as mp
import os
import queue
import sys

from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QGroupBox,
    QPushButton,
    QLabel,
    QDoubleSpinBox,
    QSpinBox,
    QCheckBox,
    QMessageBox,
)
from PySide6.QtCore import Qt, QTimer
import pyqtgraph as pg

from sine_wave_worker import persistent_worker_loop, TX_SUB_ADDR, RX_SUB_ADDR


class SineWaveWindow(QWidget):
    def __init__(self, controller=None):
        super().__init__()
        self.controller = controller
        self.worker_proc: mp.Process | None = None
        self.cmd_queue: mp.Queue | None = None
        self.data_queue: mp.Queue | None = None
        self.stop_event = None
        self._saved_conn_info = None
        self._is_streaming = False
        self.current_duration = 5.0

        self.setWindowTitle("Sine Wave Generator & Live Plot")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        # Poll the persistent child process queue (~30 FPS) on the UI thread
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll_queue)

        # Data buffers
        self.time_data = []
        self.signals = {
            "command": [],
            "feedback": [],
        }

        self._init_ui()
        self._apply_styles()
        self._ensure_worker_started()

    def _ensure_worker_started(self):
        """Pre-spawn one background worker process so Start Streaming has zero spawn delay."""
        if self.worker_proc is not None and self.worker_proc.is_alive():
            return

        self.cmd_queue = mp.Queue()
        self.data_queue = mp.Queue()
        self.stop_event = mp.Event()
        self.worker_proc = mp.Process(
            target=persistent_worker_loop,
            args=(self.cmd_queue, self.data_queue, self.stop_event),
            daemon=True,
        )
        self.worker_proc.start()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # --- Top Controls Group ---
        controls_group = QGroupBox("Sine Wave Parameters (-10V to +10V)")
        controls_layout = QVBoxLayout(controls_group)
        controls_layout.setContentsMargins(16, 22, 16, 14)
        controls_layout.setSpacing(12)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)

        # Row 0: Amplitude, Frequency, DC Offset
        self.amp_input = QDoubleSpinBox()
        self.amp_input.setRange(0.0, 10.0)
        self.amp_input.setSingleStep(0.5)
        self.amp_input.setValue(1.0)
        self.amp_input.setSuffix(" V")
        self.amp_input.setMinimumHeight(34)

        self.freq_input = QDoubleSpinBox()
        self.freq_input.setRange(0.05, 20.0)
        self.freq_input.setSingleStep(0.1)
        self.freq_input.setValue(1.0)
        self.freq_input.setSuffix(" Hz")
        self.freq_input.setMinimumHeight(34)

        self.offset_input = QDoubleSpinBox()
        self.offset_input.setRange(-10.0, 10.0)
        self.offset_input.setSingleStep(0.5)
        self.offset_input.setValue(0.0)
        self.offset_input.setSuffix(" V")
        self.offset_input.setMinimumHeight(34)

        grid.addWidget(QLabel("Amplitude:"), 0, 0)
        grid.addWidget(self.amp_input, 0, 1)
        grid.addWidget(QLabel("Frequency:"), 0, 2)
        grid.addWidget(self.freq_input, 0, 3)
        grid.addWidget(QLabel("DC Offset:"), 0, 4)
        grid.addWidget(self.offset_input, 0, 5)

        # Row 1: Phase, Duration, Time Step (Delta t: 1 to 100 ms)
        self.phase_input = QDoubleSpinBox()
        self.phase_input.setRange(0.0, 360.0)
        self.phase_input.setSingleStep(15.0)
        self.phase_input.setValue(0.0)
        self.phase_input.setSuffix(" °")
        self.phase_input.setMinimumHeight(34)

        self.duration_input = QDoubleSpinBox()
        self.duration_input.setRange(0.5, 300.0)
        self.duration_input.setSingleStep(1.0)
        self.duration_input.setValue(5.0)
        self.duration_input.setSuffix(" s")
        self.duration_input.setMinimumHeight(34)

        self.dt_input = QSpinBox()
        self.dt_input.setRange(1, 100)
        self.dt_input.setValue(10)
        self.dt_input.setSuffix(" ms")
        self.dt_input.setMinimumHeight(34)

        grid.addWidget(QLabel("Phase Shift:"), 1, 0)
        grid.addWidget(self.phase_input, 1, 1)
        grid.addWidget(QLabel("Duration:"), 1, 2)
        grid.addWidget(self.duration_input, 1, 3)
        grid.addWidget(QLabel("Time Step (Δt):"), 1, 4)
        grid.addWidget(self.dt_input, 1, 5)

        controls_layout.addLayout(grid)

        # Action Buttons + Rolling Window Controls Row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        btn_row.addStretch()

        self.start_btn = QPushButton("Start Streaming")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.setFixedSize(170, 40)
        self.start_btn.clicked.connect(self.start_streaming)
        btn_row.addWidget(self.start_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setFixedSize(110, 40)
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_streaming)
        btn_row.addWidget(self.stop_btn)

        self.clear_btn = QPushButton("Clear Plot")
        self.clear_btn.setObjectName("closeBtn")
        self.clear_btn.setFixedSize(120, 40)
        self.clear_btn.clicked.connect(self.clear_plot)
        btn_row.addWidget(self.clear_btn)

        self.fit_btn = QPushButton("Fit All")
        self.fit_btn.setObjectName("closeBtn")
        self.fit_btn.setFixedSize(100, 40)
        self.fit_btn.clicked.connect(self.fit_all_plot)
        btn_row.addWidget(self.fit_btn)

        btn_row.addSpacing(20)

        self.rolling_checkbox = QCheckBox("Rolling Window:")
        self.rolling_checkbox.setChecked(True)
        self.rolling_checkbox.toggled.connect(self._on_rolling_toggled)
        btn_row.addWidget(self.rolling_checkbox)

        self.window_input = QDoubleSpinBox()
        self.window_input.setRange(0.5, 60.0)
        self.window_input.setSingleStep(1.0)
        self.window_input.setValue(5.0)
        self.window_input.setSuffix(" s")
        self.window_input.setFixedWidth(95)
        self.window_input.setMinimumHeight(34)
        btn_row.addWidget(self.window_input)

        btn_row.addStretch()
        controls_layout.addLayout(btn_row)
        main_layout.addWidget(controls_group)

        # --- Live Plot Area ---
        pg.setConfigOptions(antialias=True)
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground("#ffffff")
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self.plot_widget.setLabel("left", "Voltage", units="V")
        self.plot_widget.setLabel("bottom", "Time", units="s")
        self.plot_widget.setYRange(-10.5, 10.5)
        self.plot_widget.addLegend(offset=(10, 10))

        self.curves = {
            "command": self.plot_widget.plot(
                [], [], name="Command (V)", pen=pg.mkPen(color="#1565c0", width=2)
            ),
            "feedback": self.plot_widget.plot(
                [], [], name="Feedback (V)", pen=pg.mkPen(color="#dc2626", width=2)
            ),
        }

        main_layout.addWidget(self.plot_widget, stretch=1)

        # --- Status Bar & Bottom Close Button ---
        self.status_label = QLabel("Ready. Logs will be saved to the 'logs/' folder.")
        self.status_label.setObjectName("statusLabel")
        main_layout.addWidget(self.status_label)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch()

        self.close_btn = QPushButton("Close")
        self.close_btn.setObjectName("closeBtn")
        self.close_btn.setFixedSize(150, 40)
        self.close_btn.clicked.connect(self.close)
        bottom_row.addWidget(self.close_btn)

        bottom_row.addStretch()
        main_layout.addLayout(bottom_row)

    def _on_rolling_toggled(self, checked: bool):
        self.window_input.setEnabled(checked)
        if not checked and self._is_streaming:
            self.plot_widget.setXRange(0, self.current_duration)

    def start_streaming(self):
        self._ensure_worker_started()

        # Drain any stale READY/old messages before starting
        while True:
            try:
                self.data_queue.get_nowait()
            except queue.Empty:
                break

        amp = self.amp_input.value()
        freq = self.freq_input.value()
        offset = self.offset_input.value()
        phase_rad = math.radians(self.phase_input.value())
        duration_sec = self.duration_input.value()
        dt_sec = self.dt_input.value() / 1000.0
        self.current_duration = duration_sec

        if (offset + amp > 10.0) or (offset - amp < -10.0):
            QMessageBox.warning(
                self,
                "Voltage Clamping",
                "Amplitude + Offset exceeds ±10V. Values will be clamped to [-10V, +10V].",
            )

        self.clear_plot()
        self.plot_widget.setYRange(-10.5, 10.5)
        if self.rolling_checkbox.isChecked():
            self.plot_widget.setXRange(0, self.window_input.value(), padding=0)
        else:
            self.plot_widget.setXRange(0, duration_sec)

        # Hand off the USB-1553 card from the GUI process to the isolated child process
        use_hardware = (
            self.controller is not None
            and getattr(self.controller, "is_connected", False)
        )
        cardnum = 0
        rt_addr = 8
        self._saved_conn_info = None

        if use_hardware:
            cardnum = self.controller.cardnum
            rt_addr = self.controller.rt_addr
            self._saved_conn_info = (
                self.controller.cardnum,
                self.controller.rt_addr,
                self.controller.sub_addr,
            )
            self.controller.disconnect()

        config = {
            "use_hardware": use_hardware,
            "cardnum": cardnum,
            "rt_addr": rt_addr,
            "tx_sub_addr": TX_SUB_ADDR,
            "rx_sub_addr": RX_SUB_ADDR,
            "amp": amp,
            "freq": freq,
            "offset": offset,
            "phase_rad": phase_rad,
            "duration_sec": duration_sec,
            "dt_sec": dt_sec,
            "log_dir": "logs",
        }

        self._is_streaming = True
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.clear_btn.setEnabled(False)
        self._set_inputs_enabled(False)

        mode_text = (
            "Hardware 1553 (Isolated Process)"
            if use_hardware
            else "Simulated (Isolated Process)"
        )
        self.status_label.setText(f"Streaming in progress ({mode_text})...")

        self.cmd_queue.put(("START", config))
        self.poll_timer.start(33)  # ~30 FPS queue drain & redraw

    def stop_streaming(self):
        if self._is_streaming and self.stop_event is not None:
            self.stop_btn.setEnabled(False)
            self.status_label.setText("Stopping stream and saving logs...")
            self.stop_event.set()

    def _poll_queue(self):
        if self.data_queue is None:
            return

        new_points = False
        done_received = False
        log_path = ""
        error_msg = None

        while True:
            try:
                msg_type, payload = self.data_queue.get_nowait()
            except queue.Empty:
                break

            if msg_type == "DATA":
                for t_val, cmd_v, fb_v in payload:
                    self.time_data.append(t_val)
                    self.signals["command"].append(cmd_v)
                    self.signals["feedback"].append(fb_v)
                new_points = True
            elif msg_type == "ERROR":
                error_msg = payload
            elif msg_type == "DONE":
                log_path = payload
                done_received = True

        if new_points:
            self._update_plot()

        if error_msg is not None:
            QMessageBox.critical(self, "Streaming / 1553 Error", error_msg)

        if done_received or (
            self.worker_proc is not None and not self.worker_proc.is_alive()
        ):
            self._finish_streaming(log_path)

    def _finish_streaming(self, log_path: str):
        self.poll_timer.stop()
        self._is_streaming = False

        # Reconnect the GUI controller so the Home / Health Check screens stay connected
        if self._saved_conn_info is not None and self.controller is not None:
            cardnum, rt_addr, sub_addr = self._saved_conn_info
            self._saved_conn_info = None
            try:
                self.controller.connect(cardnum, rt_addr, sub_addr)
            except Exception as e:
                QMessageBox.warning(
                    self,
                    "Reconnect Warning",
                    f"Stream finished, but failed to reconnect main controller: {e}",
                )

        self._update_plot()
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.clear_btn.setEnabled(True)
        self._set_inputs_enabled(True)

        if log_path:
            self.status_label.setText(
                f"Done ({len(self.time_data)} points). Saved: {os.path.basename(log_path)} — Drag graph to pan, or click 'Fit All'."
            )
        else:
            self.status_label.setText("Stopped. No data logged.")

    def clear_plot(self):
        self.time_data.clear()
        for key in self.signals:
            self.signals[key].clear()
            self.curves[key].setData([], [])
        self.status_label.setText("Plot cleared.")

    def fit_all_plot(self):
        if not self.time_data:
            return
        max_t = self.time_data[-1]
        self.plot_widget.setXRange(0, max(max_t, 0.1))
        self.plot_widget.setYRange(-10.5, 10.5)

    def _set_inputs_enabled(self, enabled: bool):
        self.amp_input.setEnabled(enabled)
        self.freq_input.setEnabled(enabled)
        self.offset_input.setEnabled(enabled)
        self.phase_input.setEnabled(enabled)
        self.duration_input.setEnabled(enabled)
        self.dt_input.setEnabled(enabled)

    def _update_plot(self):
        self.curves["command"].setData(self.time_data, self.signals["command"])
        self.curves["feedback"].setData(self.time_data, self.signals["feedback"])

        if not self.time_data:
            return

        if self.rolling_checkbox.isChecked():
            win = self.window_input.value()
            latest_t = self.time_data[-1]
            if latest_t <= win:
                self.plot_widget.setXRange(0, win, padding=0)
            else:
                self.plot_widget.setXRange(latest_t - win, latest_t, padding=0)

    def shutdown_worker(self):
        """Cleanly stop and terminate the persistent worker process when closing."""
        self.poll_timer.stop()
        self._is_streaming = False

        if self.worker_proc is not None and self.worker_proc.is_alive():
            if self.stop_event is not None:
                self.stop_event.set()
            if self.cmd_queue is not None:
                try:
                    self.cmd_queue.put_nowait(("EXIT", None))
                except Exception:
                    pass
            if self.data_queue is not None:
                attempts = 0
                while self.worker_proc.is_alive() and attempts < 20:
                    try:
                        self.data_queue.get(timeout=0.05)
                    except queue.Empty:
                        attempts += 1
            self.worker_proc.join(timeout=1.5)
            if self.worker_proc.is_alive():
                self.worker_proc.terminate()
                self.worker_proc.join(timeout=1.0)
            self.worker_proc.close()
            self.worker_proc = None

        for q in (self.cmd_queue, self.data_queue):
            if q is not None:
                q.close()
        self.cmd_queue = None
        self.data_queue = None
        self.stop_event = None

        if self._saved_conn_info is not None and self.controller is not None:
            cardnum, rt_addr, sub_addr = self._saved_conn_info
            self._saved_conn_info = None
            try:
                self.controller.connect(cardnum, rt_addr, sub_addr)
            except Exception:
                pass

    def closeEvent(self, event):
        self.shutdown_worker()
        event.accept()

    def _apply_styles(self):
        # Leave QDoubleSpinBox / QSpinBox borders untouched so Fusion draws crisp native arrows
        self.setStyleSheet("""
            QWidget {
                background-color: #f3f4f6;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 15px;
                color: #111827;
            }
            QLabel, QCheckBox {
                background-color: transparent;
            }
            QLabel#statusLabel {
                font-size: 13px;
                color: #374151;
            }
            QGroupBox {
                border: 1px solid #d1d5db;
                border-radius: 6px;
                margin-top: 14px;
                background-color: #f9fafb;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top center;
                padding: 0 12px;
                font-size: 18px;
                font-weight: bold;
                color: #111827;
            }
            QDoubleSpinBox, QSpinBox {
                background-color: #ffffff;
                color: #111827;
                font-size: 15px;
            }
            QPushButton#startBtn {
                background-color: #1565c0;
                color: #ffffff;
                font-weight: 600;
                border: 1px solid #0d47a1;
                border-radius: 4px;
            }
            QPushButton#startBtn:hover {
                background-color: #0d47a1;
            }
            QPushButton#startBtn:disabled {
                background-color: #93c5fd;
                border-color: #93c5fd;
            }
            QPushButton#stopBtn {
                background-color: #dc2626;
                color: #ffffff;
                font-weight: 600;
                border: 1px solid #b91c1c;
                border-radius: 4px;
            }
            QPushButton#stopBtn:hover {
                background-color: #b91c1c;
            }
            QPushButton#stopBtn:disabled {
                background-color: #fca5a5;
                border-color: #fca5a5;
            }
            QPushButton#closeBtn {
                background-color: #e5e7eb;
                color: #111827;
                border: 1px solid #9ca3af;
                border-radius: 4px;
            }
            QPushButton#closeBtn:hover {
                background-color: #d1d5db;
            }
        """)


if __name__ == "__main__":
    mp.freeze_support()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = SineWaveWindow()
    window.showMaximized()
    sys.exit(app.exec())