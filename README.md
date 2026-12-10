# Fast refresh for Waveshare 12.48-inch B V2

Show a PNG, JPEG or pair of packed ink planes on the 1304 × 984 black/white/red Waveshare panel. The driver remembers the last image and selects a refresh mode for each change. Tested on one B V2 with its Raspberry Pi HAT, a Raspberry Pi 5 and 64-bit Raspberry Pi OS Trixie.

[Watch the silent, timed slideshow on the physical panel](media/slideshow.mp4). It opens with the astronaut already on the glass. Watch the clock digit change, then compare the full-screen switch to the cat with the small focus marks added to its face. The timer shows real elapsed playback time, including setup and upload between slides.

## Run it

From this repository on the Pi, with the panel connected following the [Waveshare HAT wiring guide](https://www.waveshare.com/wiki/12.48inch_e-Paper_Module_(B)):

```sh
sudo apt install git python3-pil liblgpio1 libgpiolib0
git clone https://github.com/waveshareteam/12.48inch-e-paper.git vendor/12.48inch-e-paper
git -C vendor/12.48inch-e-paper checkout --detach e14d87ebef531b7314fcfbd3ce9ed6a30866c8d3
sudo python3 epd12in48.py examples/slides/01-orbit-01.png
sudo python3 examples/slideshow.py
```

Use `--waveshare-root /path/to/12.48inch-e-paper` if you already have that vendor revision elsewhere. The vendor library drives SPI through GPIO. If the driver reports that hardware SPI0 is active, disable SPI in `sudo raspi-config` and reboot before retrying. The Pi 5 fast upload uses libgpiolib. The driver falls back to the vendor GPIO routines when direct access is unavailable.

## Display your own render

```sh
sudo python3 epd12in48.py picture.png
sudo python3 epd12in48.py --full-refresh picture.png
```

Images are centered and scaled to fit. Transparent pixels become white. Red-dominant pixels use red ink, and the remaining image is dithered to black and white. For crisp text, render directly to 1304 × 984 using white, black and saturated red. Use `--rotate 0` if an image appears upside down. Images default to 180° rotation into controller coordinates.

For pre-rendered output, use `--black-bin black.bin --red-bin red.bin`. Each file is exactly 160,392 bytes, row-major from the top left in controller coordinates, eight pixels per byte, most significant bit first. Zero selects ink and one selects paper. Raw planes bypass image conversion and rotation.

## Refresh behavior

| Change | What the panel does |
| --- | --- |
| First use, forced cleaning, or expired/invalid state | Full factory refresh |
| Identical frame and valid state | Skips the physical write |
| Small black/white change, red unchanged | Drives changed pixels in windows on the four controllers |
| Red changed or windows cover at least half the panel | Shortened full-screen color refresh on qualified glass |
| Five accelerated writes since cleaning | Next changed frame gets a factory refresh |

On the filmed run at 23 °C, the display's BUSY lines stayed active for **1.30 s** for the digit and focus marks, **5.56 s** for each new photo, and **30.90 s** for the initial factory cycle. Including waveform setup, upload and power-on, but excluding process startup, initialization and sleep, the four timed writes took **1.73 s, 7.76 s, 1.80 s and 7.70 s** in order.

The fast waveforms require a measured panel temperature of 21–30 °C and a matching factory waveform fingerprint on all four controllers. The driver reads factory memory and loads temporary waveform registers. Outside this range or on an unrecognized tuning it uses a full factory refresh. Other panel revisions and long-term endurance have not been characterized.

If a previous digit or edge remains visible, use `--full-refresh` with the desired image. This works even if the image is already cached. A factory cycle also runs after reboot or when cached state is at least 24 hours old. Run the first write with sudo to create the cache in `/run/epd12in48-fast.frame`. After using another program to drive the same panel, force a factory refresh to resynchronize it.

## Tests and license

Run `python3 -m unittest discover -s tests` from the repository root with Pillow installed. The tests run without GPIO hardware or the vendor checkout.

The driver and examples are [MIT licensed](LICENSE). See the [Waveshare notice](NOTICE) and [demo image credits](examples/ASSETS.md).
