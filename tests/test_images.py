import tempfile
import unittest
from pathlib import Path

from PIL import Image

from epd12in48 import SIZE, image_planes


class ImageInputTests(unittest.TestCase):
    def test_red_black_white_and_transparency_at_both_orientations(self):
        image = Image.new('RGBA', SIZE, 'white')
        colors = [(0, 0, 0, 255), (190, 25, 30, 255), (0, 0, 0, 0)]
        for x, color in enumerate(colors):
            image.putpixel((x, 0), color)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'render.png'
            image.save(path)
            black, red = image_planes(path, 0)
            self.assertEqual((black[0], red[0]), (0x7f, 0xbf))
            black, red = image_planes(path)
            self.assertEqual((black[-1], red[-1]), (0xfe, 0xfd))

    def test_clock_and_focus_preserve_the_red_ink(self):
        slides = Path(__file__).resolve().parents[1] / 'examples' / 'slides'
        planes = [image_planes(path) for path in sorted(slides.glob('[0-9][0-9]-*.png'))]
        self.assertEqual(len(planes), 5)
        for previous, current in ((0, 1), (2, 3)):
            self.assertNotEqual(planes[previous][0], planes[current][0])
            self.assertEqual(planes[previous][1], planes[current][1])
        self.assertNotEqual(planes[1][1], planes[2][1])
        self.assertNotEqual(planes[3][1], planes[4][1])
