import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import epd12in48 as driver


class FrameStateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.shared = Path(directory.name) / 'shared.frame'
        self.legacy = Path(directory.name) / 'legacy.frame'
        paths = patch.multiple(driver, FRAME_STATE=self.shared, LEGACY_FRAME_STATE=self.legacy)
        paths.start()
        self.addCleanup(paths.stop)

    def test_first_writer_creates_group_writable_cache_and_next_writer_reuses_it(self):
        old_umask = os.umask(0o077)
        try:
            with driver.open_frame_state(os.getgid()) as state:
                state.write(b'previous image')
        finally:
            os.umask(old_umask)
        info = self.shared.stat()
        self.assertEqual(info.st_mode & 0o777, 0o660)
        self.assertEqual(info.st_gid, os.getgid())
        with driver.open_frame_state(os.getgid()) as state:
            self.assertEqual(state.read(), b'previous image')

    def test_upgrade_uses_existing_cache(self):
        self.legacy.write_bytes(b'old frame')
        with driver.open_frame_state(os.getgid()) as state:
            self.assertEqual(state.read(), b'old frame')
        self.assertFalse(self.shared.exists())

    def test_shared_cache_rejects_symlink_and_world_writable_file(self):
        target = self.shared.with_suffix('.target')
        target.write_bytes(b'untouched')
        self.shared.symlink_to(target)
        with self.assertRaises(OSError), driver.open_frame_state(os.getgid()):
            self.fail('accepted a symlink')
        self.shared.unlink()
        self.shared.touch()
        self.shared.chmod(0o666)
        with self.assertRaises(PermissionError), driver.open_frame_state(os.getgid()):
            self.fail('accepted a world-writable cache')
        self.assertEqual(target.read_bytes(), b'untouched')
