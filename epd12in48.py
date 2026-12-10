#!/usr/bin/env python3
import argparse
import ctypes
import fcntl
import hashlib
import os
import stat
import sys
import time
from contextlib import ExitStack, contextmanager
from itertools import zip_longest
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageChops, ImageOps

if not hasattr(time, 'clock'):
    time.clock = time.perf_counter

BUSY_TIMEOUT_SECONDS = 90
BUSY_LOG_INTERVAL_SECONDS = 5
TEMPERATURE_TIMEOUT_SECONDS = 5
RESET_LOW_SECONDS = 0.002
SIZE = (1304, 984)
PLANE_SIZE = SIZE[0] * SIZE[1] // 8
LEGACY_FRAME_STATE = Path('/run/epd12in48-fast.frame')
FRAME_STATE = Path('/dev/shm/epd12in48-fast.frame')
MAX_PARTIAL_WRITES = 5
# UC8179 bank 0, temperature range 4. Qualify the exact factory tuning before
# loading shorter repeat counts into volatile registers on this glass.
TR4_START = 0x425
TR4_END = 0x51C
TR4_SHA256 = '0e6f26cfc360acbac35a05ae8600476f875ba55a7e3e80510bc6ae0bf1ce0980'
FAST_REPEATS = bytes((1, 1, 1, 1, 1, 1, 4, 4, 2, 2))
# Controller order on the V2, in the coordinates of the packed framebuffer.
QUADRANTS = (
    ('S2', (0, 0, 648, 492)), ('M2', (648, 0, 1304, 492)),
    ('M1', (0, 492, 648, 984)), ('S1', (648, 492, 1304, 984)),
)


def image_planes(path, rotate=180):
    """Fit an image to white paper, separate red ink, and dither the grayscale."""
    with Image.open(path) as source:
        rgba = ImageOps.exif_transpose(source).convert('RGBA')
    fitted = ImageOps.contain(rgba, SIZE, Image.Resampling.LANCZOS)
    paper = Image.new('RGB', SIZE, 'white')
    xy = ((SIZE[0] - fitted.width) // 2, (SIZE[1] - fitted.height) // 2)
    paper.paste(fitted, xy, fitted.getchannel('A'))
    if rotate == 180:
        paper = paper.transpose(Image.Transpose.ROTATE_180)
    r, g, b = paper.split()
    stronger = ImageChops.subtract(r, ImageChops.lighter(g, b))
    ink = ImageChops.logical_and(stronger.point(lambda x: 255 if x >= 45 else 0, '1'),
                                 r.point(lambda x: 255 if x >= 96 else 0, '1'))
    gray = paper.convert('L')
    gray.paste(255, mask=ink)
    black = gray.convert('1')
    black.paste(255, mask=ink)
    return black.tobytes(), ImageOps.invert(ink.convert('L')).convert('1').tobytes()


def parse_args():
    parser = argparse.ArgumentParser(description='Update a Waveshare 12.48-inch B V2 tri-color panel.')
    parser.add_argument('image', nargs='?', type=Path, help='PNG, JPEG or other Pillow-readable image')
    parser.add_argument('--waveshare-root', type=Path,
                        default=Path(__file__).resolve().parent / 'vendor/12.48inch-e-paper',
                        help='Directory containing the Waveshare driver checkout')
    parser.add_argument('--black-bin', type=Path, help='Packed 1-bit black plane')
    parser.add_argument('--red-bin', type=Path, help='Packed 1-bit red plane')
    parser.add_argument('--rotate', type=int, choices=(0, 180), default=180,
                        help='Image rotation into controller coordinates (default 180)')
    parser.add_argument('--full-refresh', action='store_true', help='Force a factory cleaning cycle')
    args = parser.parse_args()
    if args.image and (args.black_bin or args.red_bin):
        parser.error('use either an image or the two packed planes')
    if not args.image and not (args.black_bin and args.red_bin):
        parser.error('supply an image or both --black-bin and --red-bin')
    return args


@contextmanager
def open_frame_state(gpio_gid):
    """Open the panel's shared, reboot-scoped cache while holding its GPIO lock."""
    # Keep one authoritative record on hosts that already ran the older driver.
    if LEGACY_FRAME_STATE.exists():
        with LEGACY_FRAME_STATE.open('r+b') as state:
            yield state
        return

    # /dev/shm is shared by local users. Open an existing file without following
    # links or blocking on a FIFO. Never change permissions on an existing path.
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(FRAME_STATE, flags)
    except FileNotFoundError:
        # Publish only after permissions are ready, even with a restrictive umask.
        with NamedTemporaryFile(dir=FRAME_STATE.parent, delete=False) as state:
            try:
                os.fchown(state.fileno(), -1, gpio_gid)
                os.fchmod(state.fileno(), 0o660)
                os.replace(state.name, FRAME_STATE)
            except BaseException:
                Path(state.name).unlink(missing_ok=True)
                raise
            yield state
        return

    with os.fdopen(fd, 'r+b') as state:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_gid != gpio_gid or stat.S_IMODE(info.st_mode) != 0o660):
            raise PermissionError(f'Expected a regular GPIO-group cache with mode 0660 at {FRAME_STATE}')
        yield state


def main() -> int:
    args = parse_args()
    waveshare_root = Path(args.waveshare_root).expanduser().resolve()
    libdir = waveshare_root / 'RaspberryPi' / 'python' / 'lib'
    if not libdir.exists():
        raise SystemExit(f'Waveshare python lib directory not found: {libdir}')
    if Path('/sys/class/spi_master/spi0').exists():
        raise SystemExit('Hardware SPI0 is active and conflicts with the Waveshare software SPI pins. Disable SPI0 and reboot.')

    sys.path.insert(0, str(libdir))
    import epd12in48b_V2 as driver  # type: ignore
    import epdconfig  # type: ignore

    if args.image:
        black_buf, red_buf = image_planes(args.image, args.rotate)
    else:
        black_buf, red_buf = args.black_bin.read_bytes(), args.red_bin.read_bytes()

    expected = driver.EPD_WIDTH * driver.EPD_HEIGHT // 8
    if len(black_buf) != expected:
        raise SystemExit(f'Unexpected black buffer size: {len(black_buf)} (expected {expected})')
    if len(red_buf) != expected:
        raise SystemExit(f'Unexpected red buffer size: {len(red_buf)} (expected {expected})')

    class PatchedEPD(driver.EPD):
        def Reset(self):
            epdconfig.digital_write(self.EPD_M1S1_RST_PIN, 1)
            epdconfig.digital_write(self.EPD_M2S2_RST_PIN, 1)
            time.sleep(0.2)
            epdconfig.digital_write(self.EPD_M1S1_RST_PIN, 0)
            epdconfig.digital_write(self.EPD_M2S2_RST_PIN, 0)
            time.sleep(RESET_LOW_SECONDS)
            epdconfig.digital_write(self.EPD_M1S1_RST_PIN, 1)
            epdconfig.digital_write(self.EPD_M2S2_RST_PIN, 1)
            time.sleep(0.2)

        def TurnOnDisplay(self):
            self.M1M2_SendCommand(0x04)
            wait_for_ready(
                {'M1': self.EPD_M1_BUSY_PIN, 'M2': self.EPD_M2_BUSY_PIN},
                epdconfig.digital_read, phase='Panel power on', timeout=5,
                require_busy=True,
            )
            self.M1S1M2S2_SendCommand(0x12)
            wait_for_ready(
                {
                    'M1': self.EPD_M1_BUSY_PIN,
                    'S1': self.EPD_S1_BUSY_PIN,
                    'M2': self.EPD_M2_BUSY_PIN,
                    'S2': self.EPD_S2_BUSY_PIN,
                },
                epdconfig.digital_read,
                phase='Panel refresh',
                timeout=BUSY_TIMEOUT_SECONDS,
                require_busy=True,
            )

        def M1_ReadTemperature(self):
            temperature = read_panel_temperature(self, epdconfig)
            self.panel_temperature = temperature
            degrees = temperature if temperature < 128 else temperature - 256
            print(f'Panel temperature: {degrees} °C', flush=True)
            self.M1S1M2S2_SendCommand(0xE0)
            self.M1S1M2S2_SendData(0x03)
            self.M1S1M2S2_SendCommand(0xE5)
            self.M1S1M2S2_SendData(temperature)

    # All instances of the uploader, including manual writes from other output
    # directories, serialize against the same physical GPIO device.
    with ExitStack() as stack:
        try:
            gpio = stack.enter_context(open('/dev/gpiochip0', 'r+b', buffering=0))
        except PermissionError:
            raise SystemExit('GPIO access denied. On Raspberry Pi OS, add this account to the gpio '
                             'group and start a new login session.') from None
        fcntl.flock(gpio, fcntl.LOCK_EX)
        state = stack.enter_context(open_frame_state(os.fstat(gpio.fileno()).st_gid))

        previous = b''
        if not args.full_refresh and 0 <= time.time() - os.fstat(state.fileno()).st_mtime < 86400:
            previous = state.read(2 + PLANE_SIZE * 2)  # Extra byte detects an oversized record.
        frame = black_buf + red_buf
        windows = None
        count = 0
        if len(previous) == 1 + len(frame) and previous[0] <= MAX_PARTIAL_WRITES:
            if previous[1:] == frame:
                print('Panel already displays this frame. Skipping physical refresh.', flush=True)
                return 0
            if previous[0] < MAX_PARTIAL_WRITES and previous[1:] != frame:
                windows = changed_windows(previous[1:], frame)
                count = previous[0] + 1
        # An interrupted transfer leaves the physical image uncertain.
        state.seek(0)
        state.truncate()
        print(f'Initializing Waveshare display via {libdir} using epd12in48b_V2...', flush=True)
        epd = PatchedEPD()
        refreshed = False
        try:
            epd.Init()
            start = time.perf_counter()
            old_black = None
            if count:
                differential = windows is not None and previous[1 + PLANE_SIZE:] == red_buf
                if configure_fast_waveform(epd, epdconfig, differential=differential):
                    if differential:
                        old_black = previous[1:1 + PLANE_SIZE]
                    else:
                        windows = None  # The color waveform needs a uniform background.
                else:
                    windows = None
                    count = 0  # A factory full refresh resets the conditioning interval.
            write_frame(epd, epdconfig, black_buf, red_buf, windows,
                        pixel_io=pixel_transport(epdconfig), old_black=old_black)
            print(f'Panel setup and pixel upload finished in {time.perf_counter() - start:.2f}s', flush=True)
            epd.TurnOnDisplay()
            refreshed = True
            if windows:
                epd.M1S1M2S2_SendCommand(0x92)  # Partial Out, after all BUSY lines release.
            print(f'Display refresh finished in {time.perf_counter() - start:.2f}s', flush=True)
        finally:
            if not refreshed:
                epdconfig.module_exit()
            else:
                print('Putting display to sleep...', flush=True)
                epd.EPD_Sleep()
        state.write(bytes([count]) + frame)
        return 0


def read_panel_temperature(epd, config) -> int:
    epd.M1_SendCommand(0x40)
    # A status command here changes which register the next SPI read returns.
    wait_for_ready(
        {'M1': epd.EPD_M1_BUSY_PIN}, config.digital_read,
        phase='Panel temperature read', timeout=TEMPERATURE_TIMEOUT_SECONDS,
        require_busy=True,
    )
    config.digital_write(epd.EPD_M1S1_DC_PIN, 1)
    config.digital_write(epd.EPD_M1_CS_PIN, 0)
    try:
        return config.spi_readbyte(0)
    finally:
        config.digital_write(epd.EPD_M1_CS_PIN, 1)


def configure_fast_waveform(epd, config, *, differential=False) -> bool:
    # Factory TR4 applies above 20 C through 30 C, inclusive at the upper end.
    if not 20 < epd.panel_temperature <= 30:
        return False

    for name, _ in QUADRANTS:
        command = getattr(epd, f'{name}_SendCommand')
        select = getattr(epd, f'EPD_{name}_CS_PIN')
        dc = epd.EPD_M1S1_DC_PIN if name.endswith('1') else epd.EPD_M2S2_DC_PIN
        command(0xA2)  # Read OTP. Keep factory memory read-only.
        config.digital_write(dc, 1)
        config.digital_write(select, 0)
        try:
            otp = bytes(config.spi_readbyte(0) for _ in range(TR4_END))
        finally:
            config.digital_write(select, 1)
        table = otp[TR4_START:]
        if (otp[:12] != bytes.fromhex('a5050a0f141e7f7f7f7f7f7f')
                or hashlib.sha256(table).hexdigest() != TR4_SHA256):
            print(f'Using factory waveform: {name} has different panel tuning.', flush=True)
            return False

    def send(target, command, values):
        getattr(epd, target + '_SendCommand')(command)
        send_data = getattr(epd, target + '_SendData')
        for value in values:
            send_data(value)

    for name, _ in QUADRANTS:
        # Keep the source and gate directions from the V2 vendor driver.
        setting = 0x2F if name.endswith('1') else 0x23
        send(name, 0x00, (setting | 0x10 if differential else setting,))
    for name in ('M1', 'M2'):
        send(name, 0x01, (7, 0x10 | (table[0] & 7), table[1] & 63,
                          table[2] & 63, table[3] & 63))
        send(name, 0x82, (0 if differential else table[5],))
    all_controllers = 'M1S1M2S2'
    send(all_controllers, 0x30, (0x09,))  # 80 Hz in register waveform mode.
    send(all_controllers, 0x50, (0x91, 7))  # Float the border.
    if differential:
        # In old/new mode each transition has its own table. Apply opposite
        # pulses to changed pixels and leave matching pixels at neutral.
        for command, levels in enumerate((0, 0, 0x60, 0x90, 0, 0), start=0x20):
            state = bytes((levels, 48, 48, 0, 0, 1))
            send(all_controllers, command, state.ljust(42, b'\0'))
        print('Using black/white differential waveform.', flush=True)
        return True
    # Each table has ten six-byte states. Preserve the factory pulse levels
    # and frame counts within a state. Give the final color phases more time.
    for index, command in enumerate((0x20, 0x22, 0x23, 0x24)):
        offset = 7 + index * 60
        states = bytearray(table[offset:offset + 60])
        states[5::6] = FAST_REPEATS
        send(all_controllers, command, states)
    print('Using shortened color waveform (factory range 21–30 C).', flush=True)
    return True


def wait_for_ready(pins, read_pin, *, phase: str, timeout: int, require_busy: bool = False) -> None:
    start = time.monotonic()
    next_log = 0
    seen_busy = set()

    while True:
        levels = {name: read_pin(pin) for name, pin in pins.items()}
        if any(level not in (0, 1) for level in levels.values()):
            raise RuntimeError(f'{phase}: invalid BUSY pin readings {levels}')

        pending = [name for name, level in levels.items() if level == 0]
        seen_busy.update(pending)
        never_started = [name for name in pins if require_busy and name not in seen_busy]
        elapsed = time.monotonic() - start

        if not pending and not never_started:
            print(f'{phase} ready after {elapsed:.2f}s BUSY={levels}', flush=True)
            return

        if elapsed >= timeout:
            raise TimeoutError(
                f'{phase} timed out after {timeout}s: busy={pending}, never went busy={never_started}'
            )

        if elapsed >= next_log:
            print(f'{phase} at {elapsed:.1f}s: busy={pending}, never went busy={never_started}', flush=True)
            next_log += BUSY_LOG_INTERVAL_SECONDS

        time.sleep(0.01 if elapsed < 0.5 else 0.05)


def changed_windows(previous: bytes, current: bytes):
    def changes(offset):
        old = Image.frombytes('1', SIZE, previous[offset:offset + PLANE_SIZE])
        new = Image.frombytes('1', SIZE, current[offset:offset + PLANE_SIZE])
        return ImageChops.logical_xor(old, new)

    diff = ImageChops.logical_or(changes(0), changes(PLANE_SIZE))
    windows = []
    for _, box in QUADRANTS:
        local = diff.crop(box)
        # All cascaded controllers participate. For an unchanged quadrant,
        # repaint the minimum window with its actual, already-visible pixels.
        x0, y0, x1, y1 = local.getbbox() or (0, 0, 16, 2)
        x0 = min(x0 // 8 * 8, local.width - 16)
        x1 = max((x1 + 7) // 8 * 8, x0 + 16)
        y0 = min(y0, local.height - 2)
        y1 = max(y1, y0 + 2)
        windows.append((x0, y0, x1, y1))
    area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in windows)
    return windows if area < SIZE[0] * SIZE[1] // 2 else None


def pixel_transport(config):
    # The vendor retains all six GPIO claims throughout each pixel transfer.
    fallback = config.spi_writebyte, config.digital_write
    try:
        if not Path('/proc/device-tree/model').read_bytes().startswith(b'Raspberry Pi 5 Model B'):
            return fallback
        gpio = ctypes.CDLL('libgpiolib.so.0')
        handle = ctypes.c_int.in_dll(config.spi, 'GPIO_Handle').value
        clock, data = config.EPD_SCK_PIN, config.EPD_MOSI_PIN
        selects = [getattr(config, f'EPD_{name}_CS_PIN') for name, _ in QUADRANTS]
        pins = (clock, data, *selects)
        for pin in pins:
            mode = config.spi.lgGpioGetMode(handle, pin)
            if mode < 0 or not mode & (1 << 9):  # lgpio output owned by this process
                return fallback
        if gpio.gpiolib_init() <= 0:
            return fallback
        gpio.gpio_get_name.restype = ctypes.c_char_p
        if any(gpio.gpio_get_name(pin) != f'GPIO{pin}'.encode() for pin in pins):
            return fallback
        if gpio.gpiolib_mmap() != 0:
            return fallback
        gpio.gpio_set.restype = gpio.gpio_clear.restype = None
        print('Pixel SPI: Raspberry Pi GPIO library', flush=True)
        high, low = gpio.gpio_set, gpio.gpio_clear
        def chip_select(pin, level):
            (high if level else low)(pin)
        return gpio_byte_writer(high, low, clock, data), chip_select
    except (OSError, ValueError, AttributeError):
        return fallback  # Other OS images and vendor driver builds.


def gpio_byte_writer(high, low, clock, data):
    def write_byte(value):
        last_level = None
        for mask in (128, 64, 32, 16, 8, 4, 2, 1):
            low(clock)
            level = bool(value & mask)
            if level != last_level:
                (high if level else low)(data)
                last_level = level
            high(clock)
    return write_byte


def write_frame(epd, config, black: bytes, red: bytes, windows=None, *, pixel_io=None, old_black=None) -> None:
    write_byte, chip_select = pixel_io or (config.spi_writebyte, config.digital_write)
    pins = [getattr(epd, f'EPD_{name}_CS_PIN') for name, _ in QUADRANTS]
    boxes = []
    for index, (name, box) in enumerate(QUADRANTS):
        if windows is None:
            boxes.append(box)
            continue
        x0, y0, x1, y1 = windows[index]
        boxes.append((box[0] + x0, box[1] + y0, box[0] + x1, box[1] + y1))
        if name in ('S2', 'M2'):  # Upper controllers shift sources in reverse.
            width = box[2] - box[0]
            x0, x1 = width - x1, width - x0
        command = getattr(epd, f'{name}_SendCommand')
        data = getattr(epd, f'{name}_SendData')
        command(0x91)  # Partial In, kept active through Display Refresh.
        command(0x90)
        for coordinate in (x0, x1 - 1, y0, y1 - 1):
            data(coordinate >> 8)
            data(coordinate & 255)
        # Keep the gate timing synchronized across cascaded controllers when
        # their windows cover different rows. Pixels are masked by the window.
        data(1)

    pixels = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in boxes)
    print(f'Updating {pixels} pixels ({100 * pixels / (SIZE[0] * SIZE[1]):.2f}% of panel)', flush=True)
    inverted_red = Image.frombytes('1', SIZE, red.translate(bytes(reversed(range(256)))))
    black_image = Image.frombytes('1', SIZE, black)
    if old_black is None:
        planes = (black_image, inverted_red)
    else:
        # At red pixels the two bits must match even if an input black mask
        # overlaps the red mask. Both unchanged transitions have zero drive.
        old_image = Image.frombytes('1', SIZE, old_black)
        planes = (ImageChops.logical_or(old_image, inverted_red),
                  ImageChops.logical_or(black_image, inverted_red))
    for command, image in zip((0x10, 0x13), planes):
        quadrants = [image.crop(box).tobytes() for box in boxes]

        epd.M1S1M2S2_SendCommand(command)
        config.digital_write(epd.EPD_M1S1_DC_PIN, 1)
        config.digital_write(epd.EPD_M2S2_DC_PIN, 1)
        for values in zip_longest(*quadrants):
            # One SPI byte can advance every controller needing that value.
            # A controller must stay deselected once its window is complete.
            groups = {}
            for pin, value in zip(pins, values):
                if value is not None:
                    groups.setdefault(value, []).append(pin)
            for value, selected in groups.items():
                for pin in selected:
                    chip_select(pin, 0)
                write_byte(value)
                for pin in selected:
                    chip_select(pin, 1)


if __name__ == '__main__':
    raise SystemExit(main())
