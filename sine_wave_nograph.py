from mil1553_controller import Mil1553Controller


def main():
    controller = Mil1553Controller()
    try:
        controller.connect(cardnum=0, rt_addr=8, sub_addr=4)
        controller.run_sine_wave(
            frequency=1.0,
            duration=5.0,
            amplitude=1.0,
            dt_sec=0.01,
            rt_addr=8,
            tx_sub_addr=4,
            rx_sub_addr=5,
            output_file="sine_wave_output.txt",
        )
    finally:
        controller.disconnect()


if __name__ == "__main__":
    main()