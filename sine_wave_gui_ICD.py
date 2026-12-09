import csv
import datetime
import math
import os
import random
import sys
import threading
import time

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
from PySide6.QtCore import Qt, QTimer, QThread, Signal
import pyqtgraph as pg


def voltage_to_hex14(volts: float) -> int:
    """Convert [-10V, +10V] to a 14-bit ICD word (0V = 0x3FFF, +10V = 0x1FFF, -10V = 0x2000)."""
    v = max(-10.0, min(10.0, volts))
    if v > 0:
        decimal_value = (v / 10.0) * 8191
    else:
        decimal_value = (v / 10.0) * 8191 + 16383
    return int(round(decimal_value)) & 0x3FFF


def hex14_to_voltage(word: int) -> float:
    """Convert a 14-bit ICD word back to [-10V, +10V]."""
    w = word & 0x3FFF
    if w <= 0x1FFF:
        return (w / 8191.0) * 10.0
    else:
        return ((w - 16383) / 8191.0) * 10.0


class SineWaveWorker(QThread):
    """Background worker for real-time 1553 streaming without blocking the UI."""

    finished_streaming = Signal(str, str)  # (cmd_filepath, fb_filepath)
    error_occurred = Signal(str)

    def __init__(
        self,
        controller,
        amp: float,
        freq: float,
        offset: float,
        phase_rad: float,
        duration_sec: float,
        dt_sec: float,
        time_data: list,
        signals: dict,
        data_lock: threading.Lock,
        log_dir: str = "logs",
    ):
        super().__init__()
        self.controller = controller
        self.amp = amp
        self.freq = freq
        self.offset = offset
        self.phase_rad = phase_rad
        self.duration_sec = duration_sec
        self.dt_sec = dt_sec

        self.time_data = time_data
        self.signals = signals
        self.data_lock = data_lock
        if not os.path.isabs(log_dir):
            base_dir = os.path.dirname(os.path.abspath(__file__))
            self.log_dir = os.path.join(base_dir, log_dir)
        else:
            self.log_dir = log_dir

        self._cmd_hex_log: list[int] = []
        self._fb_hex_log: list[int] = []
        self._running = True

    def stop(self):
        """Request a clean stop from the UI thread."""
        self._running = False

    def run(self):
        start_time = time.perf_counter()
        step = 0
        use_hardware = (
            self.controller is not None
            and getattr(self.controller, "is_connected", False)
        )

        try:
            while self._running:
                t = time.perf_counter() - start_time
                if t > self.duration_sec:
                    break

                # 1. Calculate command voltage and convert to 14-bit ICD hex
                raw_cmd = (
                    self.amp * math.sin(2.0 * math.pi * self.freq * t + self.phase_rad)
                    + self.offset
                )
                cmd_voltage = max(-10.0, min(10.0, raw_cmd))
                cmd_word = voltage_to_hex14(cmd_voltage)

                # 2. Send 2-word BC->RT command (Ch2 idle = 0V = 0x3FFF) & read 9-word RT->BC feedback
                if use_hardware:
                    self.controller.send_bc_to_rt([cmd_word, 0x3FFF])
                    rx_words = self.controller.receive_rt_to_bc(15)
                    if not rx_words or len(rx_words) < 2:
                        raise RuntimeError(
                            f"Expected 15 feedback words, received {len(rx_words) if rx_words else 0}."
                        )
                    fb_word = rx_words[1]  # 2nd word = Channel 1 feedback
                    fb_voltage = hex14_to_voltage(fb_word)
                else:
                    # Simulation fallback when running standalone / disconnected
                    delayed_t = max(0.0, t - 0.04)
                    sim_fb = (
                        self.amp
                        * math.sin(2.0 * math.pi * self.freq * delayed_t + self.phase_rad)
                        + self.offset
                    )
                    fb_voltage = max(
                        -10.0, min(10.0, sim_fb * 0.96 + random.uniform(-0.15, 0.15))
                    )
                    fb_word = voltage_to_hex14(fb_voltage)

                # 3. Thread-safe append to shared buffers
                with self.data_lock:
                    self.time_data.append(t)
                    self.signals["command"].append(cmd_voltage)
                    self.signals["feedback"].append(fb_voltage)

                self._cmd_hex_log.append(cmd_word)
                self._fb_hex_log.append(fb_word)

                # 4. Hybrid precision wait until next scheduled tick
                step += 1
                next_tick = start_time + (step * self.dt_sec)
                while self._running:
                    remaining = next_tick - time.perf_counter()
                    if remaining <= 0:
                        break
                    if remaining > 0.015:
                        time.sleep(remaining - 0.015)
                    else:
                        time.sleep(0)  # Yield without Windows 15.6 ms oversleep

        except Exception as e:
            self.error_occurred.emit(str(e))
        finally:
            cmd_path, fb_path = self._save_logs()
            self.finished_streaming.emit(cmd_path, fb_path)

    def _save_logs(self) -> tuple[str, str]:
        """Write commands and feedback to two separate CSV files after streaming ends."""
        with self.data_lock:
            times = list(self.time_data)
            cmds = list(self.signals["command"])
            fbs = list(self.signals["feedback"])

        if not times:
            return "", ""

        os.makedirs(self.log_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        cmd_path = os.path.join(self.log_dir, f"commands_{timestamp}.csv")
        fb_path = os.path.join(self.log_dir, f"feedback_{timestamp}.csv")

        with open(cmd_path, mode="w", newline="") as f_cmd:
            writer = csv.writer(f_cmd)
            writer.writerow(["Time_s", "Command_V", "Command_Hex"])
            for t_val, c_val, c_hex in zip(times, cmds, self._cmd_hex_log):
                writer.writerow([f"{t_val:.6f}", f"{c_val:.6f}", f"0x{c_hex:04X}"])

        with open(fb_path, mode="w", newline="") as f_fb:
            writer = csv.writer(f_fb)
            writer.writerow(["Time_s", "Feedback_V", "Feedback_Hex"])
            for t_val, fb_val, fb_hex in zip(times, fbs, self._fb_hex_log):
                writer.writerow([f"{t_val:.6f}", f"{fb_val:.6f}", f"0x{fb_hex:04X}"])

        return cmd_path, fb_path


class SineWaveWindow(QWidget):
    def __init__(self, controller=None):
        super().__init__()
        self.controller = controller
        self.worker: SineWaveWorker | None = None
        self.data_lock = threading.Lock()
        self.current_duration = 20.0

        self.setWindowTitle("Sine Wave Generator & Live Plot")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        # Plot refresh timer (~30 FPS) — runs on the UI thread
        self.plot_timer = QTimer(self)
        self.plot_timer.timeout.connect(self._update_plot)

        # Data buffers (easy to extend later with "current", "velocity", etc.)
        self.time_data = []
        self.signals = {
            "command": [],
            "feedback": [],
        }

        self._init_ui()
        self._apply_styles()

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
        self.amp_input.setValue(5.0)
        self.amp_input.setSuffix(" V")

        self.freq_input = QDoubleSpinBox()
        self.freq_input.setRange(0.05, 20.0)
        self.freq_input.setSingleStep(0.1)
        self.freq_input.setValue(1.0)
        self.freq_input.setSuffix(" Hz")

        self.offset_input = QDoubleSpinBox()
        self.offset_input.setRange(-10.0, 10.0)
        self.offset_input.setSingleStep(0.5)
        self.offset_input.setValue(0.0)
        self.offset_input.setSuffix(" V")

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

        self.duration_input = QDoubleSpinBox()
        self.duration_input.setRange(0.5, 300.0)
        self.duration_input.setSingleStep(1.0)
        self.duration_input.setValue(20.0)
        self.duration_input.setSuffix(" s")

        self.dt_input = QSpinBox()
        self.dt_input.setRange(1, 100)
        self.dt_input.setValue(20)
        self.dt_input.setSuffix(" ms")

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
        btn_row.addWidget(self.window_input)

        btn_row.addStretch()
        controls_layout.addLayout(btn_row)
        main_layout.addWidget(controls_group)

        # --- Live Plot Area ---
        pg.setConfigOptions(antialias=False)
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground("#ffffff")
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self.plot_widget.setLabel("left", "Voltage", units="V")
        self.plot_widget.setLabel("bottom", "Time", units="s")
        self.plot_widget.setYRange(-10.5, 10.5)
        self.plot_widget.addLegend(offset=(10, 10))

        # Curves dictionary — add future variables (current, velocity, etc.) here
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
        if not checked and self.worker is not None and self.worker.isRunning():
            self.plot_widget.setXRange(0, self.current_duration)

    def start_streaming(self):
        amp = self.amp_input.value()
        freq = self.freq_input.value()
        offset = self.offset_input.value()
        phase_rad = math.radians(self.phase_input.value())
        duration_sec = self.duration_input.value()
        dt_sec = self.dt_input.value() / 1000.0
        self.current_duration = duration_sec

        # Warn if wave will clip outside [-10V, +10V]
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

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.clear_btn.setEnabled(False)
        self._set_inputs_enabled(False)

        mode_text = (
            "Hardware 1553"
            if (self.controller is not None and getattr(self.controller, "is_connected", False))
            else "Simulated"
        )
        self.status_label.setText(f"Streaming in progress ({mode_text})...")

        self.worker = SineWaveWorker(
            controller=self.controller,
            amp=amp,
            freq=freq,
            offset=offset,
            phase_rad=phase_rad,
            duration_sec=duration_sec,
            dt_sec=dt_sec,
            time_data=self.time_data,
            signals=self.signals,
            data_lock=self.data_lock,
        )
        self.worker.finished_streaming.connect(self._on_streaming_finished)
        self.worker.error_occurred.connect(self._on_worker_error)

        self.worker.start()
        self.plot_timer.start(33)  # ~30 FPS graph updates

    def stop_streaming(self):
        if self.worker is not None and self.worker.isRunning():
            self.stop_btn.setEnabled(False)
            self.status_label.setText("Stopping stream and saving logs...")
            self.worker.stop()

    def _on_streaming_finished(self, cmd_path: str, fb_path: str):
        self.plot_timer.stop()
        self._update_plot()  # Final redraw at current zoom (no auto zoom-out)

        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.clear_btn.setEnabled(True)
        self._set_inputs_enabled(True)

        if cmd_path and fb_path:
            self.status_label.setText(
                f"Done ({len(self.time_data)} points). Saved: {os.path.basename(cmd_path)} & {os.path.basename(fb_path)} — Drag graph to pan, or click 'Fit All'."
            )
        else:
            self.status_label.setText("Stopped. No data logged.")

    def _on_worker_error(self, error_msg: str):
        QMessageBox.critical(self, "Streaming / 1553 Error", error_msg)

    def clear_plot(self):
        with self.data_lock:
            self.time_data.clear()
            for key in self.signals:
                self.signals[key].clear()
                self.curves[key].setData([], [])
        self.status_label.setText("Plot cleared.")

    def fit_all_plot(self):
        """Zoom out to fit the entire captured run on one screen."""
        with self.data_lock:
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
        with self.data_lock:
            t_snap = list(self.time_data)
            cmd_snap = list(self.signals["command"])
            fb_snap = list(self.signals["feedback"])

        self.curves["command"].setData(t_snap, cmd_snap)
        self.curves["feedback"].setData(t_snap, fb_snap)

        if not t_snap:
            return

        if self.rolling_checkbox.isChecked():
            win = self.window_input.value()
            latest_t = t_snap[-1]
            if latest_t <= win:
                self.plot_widget.setXRange(0, win, padding=0)
            else:
                self.plot_widget.setXRange(latest_t - win, latest_t, padding=0)

    def closeEvent(self, event):
        self.plot_timer.stop()
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(2000)
        event.accept()

    def _apply_styles(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #f3f4f6;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 15px;
                color: #111827;
            }
            QLabel {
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
                min-height: 28px;
                font-size: 15px;
            }
            QPushButton#startBtn {
                background-color: #1565c0;
                color: #ffffff;
                font-weight: 600;
                border: none;
                border-radius: 4px;
            }
            QPushButton#startBtn:hover {
                background-color: #0d47a1;
            }
            QPushButton#startBtn:disabled {
                background-color: #93c5fd;
            }
            QPushButton#stopBtn {
                background-color: #dc2626;
                color: #ffffff;
                font-weight: 600;
                border: none;
                border-radius: 4px;
            }
            QPushButton#stopBtn:hover {
                background-color: #b91c1c;
            }
            QPushButton#stopBtn:disabled {
                background-color: #fca5a5;
            }
            QPushButton#closeBtn {
                background-color: #c7cbd1;
                color: #111827;
                border: 1px solid #9ca3af;
                border-radius: 4px;
            }
            QPushButton#closeBtn:hover {
                background-color: #b5bac2;
            }
        """)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = SineWaveWindow()
    window.show()

    screen = app.primaryScreen().availableGeometry()
    frame_w = window.frameGeometry().width() - window.geometry().width()
    frame_h = window.frameGeometry().height() - window.geometry().height()
    window.move(screen.x(), screen.y())
    window.resize(screen.width() - frame_w, screen.height() - frame_h)

    sys.exit(app.exec())