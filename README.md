# Up to 24× faster refresh on the Waveshare 12.48-inch e-Paper (B) V2

**A clock digit in 1.30 s. A new black/white/red photo in 5.56 s.** Waveshare’s stock Python driver runs a full refresh for either change. On our test panel that factory ink cycle took **30.90 s**.

This Raspberry Pi e-ink driver takes a PNG or JPEG, compares it with the last image, and chooses the refresh mode automatically. The same command works for a clock, a weather dashboard or a photo slideshow.

## Watch the demo

https://github.com/user-attachments/assets/0838c72f-14ca-4ef1-824f-35d99c8a2572

The 28-second recording shows the physical panel in real time. Watch the astronaut’s last clock digit change, then look for the four focus marks on the cat’s face. [Download the silent MP4](https://github.com/spicemank/epd12in48-fast/raw/refs/heads/main/media/slideshow.mp4).

## Refresh speed on Raspberry Pi 5

| Change on screen | Factory ink cycle | Fast ink cycle | Speedup |
| --- | ---: | ---: | ---: |
| One clock digit or four black focus marks | 30.90 s | 1.30 s | 23.8× |
| A different full-screen tri-color photo | 30.90 s | 5.56 s | 5.6× |
| Same image again | — | Skips the write | — |

Measured on one 1304 × 984 B V2 panel at 23 °C with the Waveshare HAT and 64-bit Raspberry Pi OS Trixie. The table times the ink moving, from the refresh command until all four controllers signal ready. The 30.90 s baseline is this driver’s forced factory cycle on the same panel. Waveshare specifies 37 s for a full refresh, and its stock Python driver, `epd12in48b_V2.py`, writes both ink planes in full. [Waveshare specifications](https://www.waveshare.com/wiki/12.48inch_e-Paper_Module_(B)) · [Stock V2 Python driver](https://github.com/waveshareteam/12.48inch-e-paper/blob/e14d87ebef531b7314fcfbd3ce9ed6a30866c8d3/RaspberryPi/python/lib/epd12in48b_V2.py#L135-L210)

Including waveform setup, pixel upload and power-on, the digit took **1.73 s**, the focus marks **1.80 s**, and the two photo changes **7.70–7.76 s**. Those timings exclude process startup, initialization and sleep. The video includes the time between slides.

## How it works

E-paper holds the last picture after the panel goes to sleep. To change it, the controller applies a sequence of voltage pulses that move the ink. That sequence is called a *waveform*. The driver remembers the last picture so it can choose a shorter sequence for the next one.

- **When the clock ticks**, the Pi compares the old and new ink patterns. It finds a small rectangle around the changed pixels in each of the panel’s four quadrants and sends the old and new black pixels for those rectangles. Pixels switching from white to black get a pulse in one direction. Pixels switching back get the opposite pulse. Matching pixels get no drive, so the astronaut and the red lettering stay in place.
- **When the astronaut changes to the cat**, the driver redraws the whole screen. It does this whenever red changes or the update rectangles together cover at least half the panel. It uses the panel’s factory pulse levels and durations but repeats the pulse groups fewer times. That’s why even a completely different photo appears faster.
- **When the picture is identical**, a match with the saved frame lets the Pi skip the upload and leave the panel asleep.

The fast modes require a matching factory waveform on all four controllers and a panel temperature of 21–30 °C. If either check fails, or the driver has no reliable previous picture, it uses the full factory cycle. Periodic factory cycles also help clear faint traces left by fast updates.

## Quick start on Raspberry Pi

Connect the B V2 panel and HAT using the [Waveshare wiring guide](https://www.waveshare.com/wiki/12.48inch_e-Paper_Module_(B)). Run the driver as your regular Raspberry Pi OS user. You need GPIO access (normally the `gpio` group), Git, Python 3, Pillow and the vendor library’s `liblgpio1` dependency. The Pi 5 fast upload also uses `libgpiolib0`. Run these commands from this repository on the Pi.

```sh
git clone https://github.com/waveshareteam/12.48inch-e-paper.git vendor/12.48inch-e-paper
git -C vendor/12.48inch-e-paper checkout --detach e14d87ebef531b7314fcfbd3ce9ed6a30866c8d3
python3 examples/slideshow.py
```

If system packages are missing, an administrator can install them once with `apt install git python3-pil liblgpio1 libgpiolib0`. If you see “GPIO access denied”, check `id -nG`. An administrator can add your account with `usermod -aG gpio LOGIN`. Log out and back in for the new group to take effect.

The first slide takes a full factory refresh to establish a clean image. The next four slides demonstrate partial refresh and fast color refresh. If the vendor checkout is already installed elsewhere, pass `--waveshare-root /path/to/12.48inch-e-paper`.

## Display a PNG, JPEG or framebuffer

```sh
python3 epd12in48.py picture.png
```

For sharp dashboard text, render at **1304 × 984** using white, black and saturated red. Other image sizes are scaled to fit and centered. Transparent pixels become white, red-dominant pixels use red ink, and the remaining image is dithered to black and white. Images default to 180° rotation into controller coordinates. Use `--rotate 0` if yours appears upside down.

For a renderer that already produces packed ink planes, bypass image conversion and rotation.

```sh
python3 epd12in48.py --black-bin black.bin --red-bin red.bin
```

Each plane is 160,392 bytes in controller coordinates, row-major from the top left, eight pixels per byte, most significant bit first. Zero selects ink and one selects paper.

## Ghosting and hardware notes

After five accelerated writes, the next changed frame gets a factory cleaning cycle. If a digit leaves a faint outline, request that cycle immediately, even for an image already on screen.

```sh
python3 epd12in48.py --full-refresh picture.png
```

**Panel compatibility.** The driver loads the fast waveforms into temporary registers and leaves factory memory intact. Testing covers one B V2 panel. Long-term endurance and other revisions remain unverified.

**Frame cache.** The first write creates `/dev/shm/epd12in48-fast.frame` automatically. GPIO users share one cache and take turns writing to the panel. On upgrades, the driver continues using an existing `/run/epd12in48-fast.frame` for the rest of that boot. After a reboot, an interrupted write or 24 hours without updating the cache, the next write uses a factory refresh. After another program writes to the panel, use `--full-refresh` once to resynchronize it.

**GPIO and SPI.** The HAT uses software SPI. If the driver reports a hardware SPI0 conflict, an administrator can disable SPI in `raspi-config` and reboot. The fast Pi 5 upload uses libgpiolib and falls back to the vendor GPIO routines when direct access is unavailable.

## Tests and license

Run `python3 -m unittest discover -s tests` from the repository root with Pillow installed. The tests run without GPIO hardware or the vendor checkout.

The driver and examples are [MIT licensed](LICENSE). See the [Waveshare notice](NOTICE) and [demo image credits](examples/ASSETS.md).
