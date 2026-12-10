import hashlib
import unittest
from unittest.mock import Mock, call, patch

from PIL import Image

import epd12in48 as display


class WindowTests(unittest.TestCase):
    def test_pixel_writer_clocks_each_byte_most_significant_bit_first(self):
        levels = {}
        bits = []
        def drive(pin, level):
            levels[pin] = level
            if pin == 'clock' and level:
                bits.append(levels['data'])
            if pin == 'data':
                self.assertEqual(levels['clock'], 0)

        writer = display.gpio_byte_writer(lambda pin: drive(pin, 1),
                                          lambda pin: drive(pin, 0), 'clock', 'data')
        for value in range(256):
            bits.clear()
            writer(value)
            self.assertEqual(bits, [int(bit) for bit in f'{value:08b}'])

    def test_temperature_register_stays_selected_until_read(self):
        bus = Mock()
        epd = bus.epd
        epd.EPD_M1_BUSY_PIN = 5
        epd.EPD_M1S1_DC_PIN = 13
        epd.EPD_M1_CS_PIN = 8
        bus.config.digital_read.side_effect = [0, 1]
        bus.config.spi_readbyte.return_value = 22
        self.assertEqual(display.read_panel_temperature(epd, bus.config), 22)
        self.assertEqual(bus.mock_calls, [
            call.epd.M1_SendCommand(0x40),
            call.config.digital_read(5), call.config.digital_read(5),
            call.config.digital_write(13, 1), call.config.digital_write(8, 0),
            call.config.spi_readbyte(0), call.config.digital_write(8, 1),
        ])

    def test_fast_waveform_qualifies_all_chips_before_writing_registers(self):
        epd = Mock()
        config = Mock()
        raw = bytearray(display.TR4_END)
        raw[:12] = bytes.fromhex('a5050a0f141e7f7f7f7f7f7f')
        table = bytes(range(247))
        raw[display.TR4_START:] = table
        for temp in (20, 31, 255):
            epd.panel_temperature = temp
            self.assertFalse(display.configure_fast_waveform(epd, config))
        self.assertEqual(config.mock_calls, [])

        with patch.object(display, 'TR4_SHA256', hashlib.sha256(table).hexdigest()):
            epd.panel_temperature = 21
            different = raw.copy()
            different[-1] ^= 1
            config.spi_readbyte.side_effect = iter(raw * 3 + different)
            self.assertFalse(display.configure_fast_waveform(epd, config))
            self.assertEqual(epd.M1S1M2S2_SendCommand.call_count, 0)
            for name, _ in display.QUADRANTS:
                getattr(epd, name + '_SendData').assert_not_called()

            config.spi_readbyte.side_effect = iter(raw * 4)
            epd.panel_temperature = 30
            self.assertTrue(display.configure_fast_waveform(epd, config))
            color_calls = epd.mock_calls[:]
            epd.reset_mock()
            config.spi_readbyte.side_effect = iter(raw * 4)
            self.assertTrue(display.configure_fast_waveform(epd, config, differential=True))
            for name, _ in display.QUADRANTS:
                mode = 0x3F if name.endswith('1') else 0x33
                self.assertIn(call(mode), getattr(epd, name + '_SendData').call_args_list)
        def broadcast_registers(calls):
            registers = {}
            for method, args, _ in calls:
                if method == 'M1S1M2S2_SendCommand':
                    current = args[0]
                    registers[current] = bytearray()
                elif method == 'M1S1M2S2_SendData':
                    registers[current].extend(args)
            return registers

        differential = broadcast_registers(epd.mock_calls)
        for command, levels in enumerate((0, 0, 0x60, 0x90, 0, 0), start=0x20):
            self.assertEqual(differential[command],
                             bytes((levels, 48, 48, 0, 0, 1)) + bytes(36))

        commands = broadcast_registers(color_calls)
        self.assertEqual(commands[0x30], bytes((0x09,)))
        for index, command in enumerate((0x20, 0x22, 0x23, 0x24)):
            original = table[7 + 60 * index:67 + 60 * index]
            result = commands[command]
            self.assertEqual(len(result), 60)
            self.assertEqual(result[5::6], display.FAST_REPEATS)
            for field in range(5):
                self.assertEqual(result[field::6], original[field::6])

    def test_partial_transfer_across_seams_and_at_outer_edges(self):
        black = Image.new('1', display.SIZE, 255)
        red = black.copy()
        old = black.tobytes() + red.tobytes()
        for x, y in ((647, 491), (648, 491), (647, 492), (1303, 983)):
            black.putpixel((x, y), 0)
        red.putpixel((650, 492), 0)
        windows = display.changed_windows(old, black.tobytes() + red.tobytes())

        # A corner and a seam in one quadrant expand its window to full width
        # and height. Clearing the corner shrinks it back to the seam.
        self.assertEqual(windows[3], (0, 0, 656, 492))
        black.putpixel((1303, 983), 255)
        windows = display.changed_windows(old, black.tobytes() + red.tobytes())
        self.assertEqual(windows, [(632, 490, 648, 492), (0, 490, 16, 492),
                                   (632, 0, 648, 2), (0, 0, 16, 2)])

        epd = Mock()
        config = Mock()
        selected = set()
        streams = {name: {} for name in ('S2', 'M2', 'M1', 'S1')}
        current_command = {}
        def command_all(command):
            for name in streams:
                current_command[name] = command
                streams[name][command] = bytearray()

        def chip_select(pin, level):
            if pin in streams:
                if level:
                    selected.remove(pin)
                else:
                    selected.add(pin)

        def transmit(value):
            for name in selected:
                streams[name][current_command[name]].append(value)

        epd.M1S1M2S2_SendCommand.side_effect = command_all
        config.digital_write.side_effect = chip_select
        config.spi_writebyte.side_effect = transmit
        for name in streams:
            setattr(epd, f'EPD_{name}_CS_PIN', name)

        display.write_frame(epd, config, black.tobytes(), red.tobytes(), windows)
        # Reversed top source order places the two top windows at opposite
        # controller addresses. Display bytes still arrive in raster order.
        expected_x = dict(S2=0, M2=640, M1=632, S1=0)
        for index, (name, quadrant) in enumerate(display.QUADRANTS):
            x0, y0, x1, y1 = windows[index]
            expected = (expected_x[name], expected_x[name] + 15, y0, y1 - 1)
            address = b''.join(value.to_bytes(2, 'big') for value in expected) + bytes([1])
            self.assertEqual([call.args[0] for call in getattr(epd, name + '_SendData').call_args_list],
                             list(address))
            for command, plane in ((0x10, black), (0x13, red)):
                data = plane.crop(quadrant).crop((x0, y0, x1, y1)).tobytes()
                if command == 0x13:
                    data = bytes(value ^ 255 for value in data)
                self.assertEqual(streams[name][command], data)

        # Red has priority over overlapping black data. An old and a new bit
        # of one at every red pixel select the neutral white-to-white table.
        old_black = Image.new('1', display.SIZE, 0)
        display.write_frame(epd, config, black.tobytes(), red.tobytes(), windows,
                            old_black=old_black.tobytes())
        for index, (name, quadrant) in enumerate(display.QUADRANTS):
            window = windows[index]
            untouched = red.crop(quadrant).crop(window).tobytes()
            self.assertEqual(streams[name][0x10], bytes(255 ^ b for b in untouched))
            target = black.crop(quadrant).crop(window).tobytes()
            self.assertEqual(streams[name][0x13],
                             bytes(b | (255 ^ r) for b, r in zip(target, untouched)))

    def test_full_frame_fallback(self):
        size = display.PLANE_SIZE * 2
        self.assertIsNone(display.changed_windows(bytes(size), b'\xff' * size))


if __name__ == '__main__':
    unittest.main()
