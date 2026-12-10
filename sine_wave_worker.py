import datetime
import math
import os
import time

# Verified ICD sub-addresses (BC->RT on SA 4, RT->BC on SA 5)
TX_SUB_ADDR = 4
RX_SUB_ADDR = 5


def tohex(voltage: float) -> int:
    """Convert voltage [-10V, +10V] to 16-bit command word (BC -> RT)."""
    v = max(-10.0, min(10.0, float(voltage)))
    if v > 0:
        decimal_value = (v / 10.0) * 8191
    else:
        decimal_value = (v / 10.0) * 8191 + 16383
    return int(round(decimal_value))


def tovolts(hexval: int) -> float:
    """Convert 16-bit feedback word to voltage (RT -> BC)."""
    return (hexval / 819.2) - 10.0


def _save_log(records: list, log_dir: str) -> str:
    """Write tab-separated Timestamp, Command, Feedback, and Hex words after the run."""
    if not records:
        return ""

    os.makedirs(log_dir, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filepath = os.path.join(log_dir, f"sine_wave_{timestamp}.txt")

    with open(filepath, "w", encoding="utf-8") as f:
        f.write("Timestamp\tCommand_V\tFeedback_V\tCommand_Hex\tFeedback_Hex\n")
        for t_val, cmd_v, fb_v, cmd_hex, fb_hex in records:
            f.write(
                f"{t_val:.6f}\t{cmd_v:.6f}\t{fb_v:.6f}\t0x{cmd_hex:04X}\t0x{fb_hex:04X}\n"
            )

    return filepath


def _run_single_stream(config: dict, data_queue, stop_event):
    use_hardware = config["use_hardware"]
    cardnum = config["cardnum"]
    rt_addr = config["rt_addr"]
    tx_sub_addr = config.get("tx_sub_addr", TX_SUB_ADDR)
    rx_sub_addr = config.get("rx_sub_addr", RX_SUB_ADDR)

    amp = config["amp"]
    freq = config["freq"]
    offset = config["offset"]
    phase_rad = config["phase_rad"]
    duration_sec = config["duration_sec"]
    dt_sec = config["dt_sec"]
    log_dir = config.get("log_dir", "logs")

    controller = None
    records = []
    batch = []
    last_flush = time.perf_counter()
    ch2_zero_word = tohex(0.0)  # 0V = 0x3FFF

    try:
        if use_hardware:
            from mil1553_controller import Mil1553Controller

            controller = Mil1553Controller()
            controller.connect(cardnum, rt_addr, tx_sub_addr)

        start_time = time.perf_counter()
        next_tick = start_time

        while not stop_event.is_set():
            t = time.perf_counter() - start_time
            if t > duration_sec:
                break

            # 1. Calculate Channel 1 command voltage & convert to hex
            raw_cmd = amp * math.sin(2.0 * math.pi * freq * t + phase_rad) + offset
            cmd_v = max(-10.0, min(10.0, raw_cmd))
            cmd_word = tohex(cmd_v)

            # 2. Talk to 1553 hardware (or clean, noise-free simulation when disconnected)
            if use_hardware:
                controller.send_bc_to_rt(rt_addr, tx_sub_addr, [cmd_word, ch2_zero_word])
                _, rx_words = controller.receive_rt_to_bc(rt_addr, rx_sub_addr, 15)
                fb_word = rx_words[0]  # 1st word = Channel 1 feedback
                fb_v = tovolts(fb_word)
            else:
                delayed_t = max(0.0, t - 0.04)
                sim_fb = (
                    amp * math.sin(2.0 * math.pi * freq * delayed_t + phase_rad)
                    + offset
                )
                fb_v = max(-10.0, min(10.0, sim_fb * 0.96))
                fb_word = int(round((fb_v + 10.0) * 819.2))

            records.append((t, cmd_v, fb_v, cmd_word, fb_word))
            batch.append((t, cmd_v, fb_v))

            # 3. Flush batches to GUI ~30 times/sec to avoid IPC overhead
            now = time.perf_counter()
            if (now - last_flush) >= 0.033:
                data_queue.put(("DATA", batch))
                batch = []
                last_flush = now

            # 4. Self-resyncing wait (high-res sleep + short final spin)
            next_tick += dt_sec
            if next_tick < now:
                next_tick = now + dt_sec

            while not stop_event.is_set():
                rem = next_tick - time.perf_counter()
                if rem <= 0:
                    break
                if rem > 0.002:
                    time.sleep(rem - 0.002)

        if batch:
            data_queue.put(("DATA", batch))

    except Exception as e:
        data_queue.put(("ERROR", str(e)))
    finally:
        if controller is not None:
            try:
                controller.disconnect()
            except Exception:
                pass

        log_path = _save_log(records, log_dir)
        data_queue.put(("DONE", log_path))


def persistent_worker_loop(cmd_queue, data_queue, stop_event):
    """
    Long-lived background OS process spawned once when SineWaveWindow opens.
    Eliminates the ~1-2 second Windows multiprocessing spawn delay on Start Streaming.
    """
    data_queue.put(("READY", None))
    while True:
        cmd, payload = cmd_queue.get()
        if cmd == "EXIT":
            break
        elif cmd == "START":
            stop_event.clear()
            _run_single_stream(payload, data_queue, stop_event)