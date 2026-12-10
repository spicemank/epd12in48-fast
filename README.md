# Up to 24× faster refresh on the Waveshare 12.48-inch e-Paper (B) V2

**A clock digit in 1.30 s. A new black/white/red photo in 5.56 s.** Waveshare’s stock Python driver runs a full refresh for either change. On our test panel that factory ink cycle took **30.90 s**.

This Raspberry Pi e-ink driver takes a PNG or JPEG, compares it with the last image, and chooses the refresh mode automatically. The same command works for a clock, a weather dashboard or a photo slideshow.

[![Watch the timed hardware demo showing an astronaut clock, a cat with focus marks and a rocket launch on the actual e-paper display](media/slideshow-preview.jpg)](media/slideshow.mp4)

[Watch the 28-second demo with an elapsed timer](media/slideshow.mp4). The astronaut’s last digit changes first. Watch the cat’s face for the second small update, when four focus marks appear.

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

Connect the B V2 panel and HAT using the [Waveshare wiring guide](https://www.waveshare.com/wiki/12.48inch_e-Paper_Module_(B)). From this repository on the Pi, install the dependencies and the tested vendor driver revision.

```sh
sudo apt install git python3-pil liblgpio1 libgpiolib0
git clone https://github.com/waveshareteam/12.48inch-e-paper.git vendor/12.48inch-e-paper
git -C vendor/12.48inch-e-paper checkout --detach e14d87ebef531b7314fcfbd3ce9ed6a30866c8d3
sudo python3 examples/slideshow.py
```

The first slide takes a full factory refresh to establish a clean image. The next four slides demonstrate partial refresh and fast color refresh. If the vendor checkout is already installed elsewhere, pass `--waveshare-root /path/to/12.48inch-e-paper`.

## Display a PNG, JPEG or framebuffer

```sh
sudo python3 epd12in48.py picture.png
```

For sharp dashboard text, render at **1304 × 984** using white, black and saturated red. Other image sizes are scaled to fit and centered. Transparent pixels become white, red-dominant pixels use red ink, and the remaining image is dithered to black and white. Images default to 180° rotation into controller coordinates. Use `--rotate 0` if yours appears upside down.

For a renderer that already produces packed ink planes, bypass image conversion and rotation.

```sh
sudo python3 epd12in48.py --black-bin black.bin --red-bin red.bin
```

Each plane is 160,392 bytes in controller coordinates, row-major from the top left, eight pixels per byte, most significant bit first. Zero selects ink and one selects paper.

## Ghosting and hardware notes

After five accelerated writes, the next changed frame gets a factory cleaning cycle. If a digit leaves a faint outline, request that cycle immediately, even for an image already on screen.

```sh
sudo python3 epd12in48.py --full-refresh picture.png
```

**Panel compatibility.** The driver loads the fast waveforms into temporary registers and leaves factory memory intact. Testing covers one B V2 panel. Long-term endurance and other revisions remain unverified.

**Frame cache.** Run the first write with sudo to create `/run/epd12in48-fast.frame`. After a reboot, an interrupted write or 24 hours without updating the cache, the next write uses a factory refresh. After another program writes to the panel, use `--full-refresh` once to resynchronize it.

**GPIO and SPI.** The HAT uses software SPI. If the driver reports a hardware SPI0 conflict, disable SPI in `sudo raspi-config` and reboot. The fast Pi 5 upload uses libgpiolib and falls back to the vendor GPIO routines when direct access is unavailable.

## Tests and license

Run `python3 -m unittest discover -s tests` from the repository root with Pillow installed. The tests run without GPIO hardware or the vendor checkout.

The driver and examples are [MIT licensed](LICENSE). See the [Waveshare notice](NOTICE) and [demo image credits](examples/ASSETS.md).
