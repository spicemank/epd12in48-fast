"""Show all five example frames on the physical panel, with no delay between writes."""
import argparse
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--waveshare-root', type=Path, help='Override the vendor checkout directory')
args = parser.parse_args()
driver = [sys.executable, str(here.parent / 'epd12in48.py')]
if args.waveshare_root:
    driver.extend(['--waveshare-root', str(args.waveshare_root)])
for slide in sorted((here / 'slides').glob('[0-9][0-9]-*.png')):
    print(slide.stem, flush=True)
    subprocess.run([*driver, str(slide)], check=True)
