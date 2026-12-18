"""Keyboard preferences on a temporary filesystem, with no app or device."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from space_keys import load_keys, save_keys


class SpaceKeysTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'prefs' / 'keys.json'

    def test_missing_partial_and_reset(self):
        self.assertEqual(load_keys(self.path), {})
        self.assertFalse(self.path.parent.exists())
        values = {'up': 'KeyE', 'fineUp': 'Shift+KeyE', 'stop': 'Escape'}
        save_keys(self.path, values)
        self.assertEqual(load_keys(self.path), values)
        save_keys(self.path, {})
        self.assertEqual(json.loads(self.path.read_text()), {})
        self.assertEqual(load_keys(self.path), {})

    def test_every_action_round_trips(self):
        actions = ('forward back left right up down fineUp fineDown pitchUp pitchDown '
                   'rollMinus rollPlus open close slow normal fast manual stop '
                   'wristRotate wristExpand auxRotate auxExpand recenter bindings').split()
        mapping = {action: 'Key'+chr(65+i) for i, action in enumerate(actions)}
        save_keys(self.path, mapping)
        self.assertEqual(load_keys(self.path), mapping)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_physical_keys_with_optional_shift(self):
        keys = ('KeyA KeyZ Digit0 Digit9 Numpad0 Numpad9 NumpadEnter NumpadAdd '
                'NumpadSubtract NumpadMultiply NumpadDivide NumpadDecimal ArrowUp '
                'ArrowDown ArrowLeft ArrowRight Enter Space Backspace Delete Insert '
                'Home End PageUp PageDown BracketLeft BracketRight Backquote Minus '
                'Equal Backslash Semicolon Quote Comma Period Slash F1 F10 F12')
        for prefix in ('', 'Shift+'):
            for key in keys.split():
                mapping = {'bindings': prefix+key}
                with self.subTest(mapping=mapping):
                    save_keys(self.path, mapping)
                    self.assertEqual(load_keys(self.path), mapping)

    def test_invalid_input_does_not_overwrite_valid_file(self):
        original = {'stop': 'Escape', 'close': 'Space'}
        save_keys(self.path, original)
        invalid = [[], None, 'KeyA', {'mystery': 'KeyA'}, {'open': 'Escape'},
                   {'stop': 'Shift+Escape'}, {'up': 'KeyU', 'down': 'KeyU'}]
        invalid += [{'open': code} for code in (
            0, False, None, [], {}, '', ' ', 'Keya', 'A', 'KeyAA', 'Shift+',
            'Shift+Shift+KeyW', 'Alt+KeyW', 'Control+KeyA', 'Meta+KeyA',
            'Digit10', 'Numpad10', 'F0', 'F01', 'F13', ' KeyW', 'KeyW\n', 'Tab')]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    save_keys(self.path, value)
                self.assertEqual(load_keys(self.path), original)

    def test_malformed_or_ambiguous_files_are_rejected(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b'['*2000+b']'*2000)
        with self.assertRaises(ValueError):
            load_keys(self.path)
        for raw in (b'{', b'\xff', b'null', b'[]', b'{"up":null}',
                    b'{"manual":"Escape"}', b'{"alien":"KeyA"}',
                    b'{"up":"KeyA","down":"KeyA"}', b'{"up":"KeyA","up":"KeyB"}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    load_keys(self.path)

    def test_io_failure_preserves_old_mapping_and_cleans_up(self):
        old = {'up': 'KeyU'}
        save_keys(self.path, old)
        for target in ('space_keys.os.fsync', 'space_keys.Path.replace'):
            with self.subTest(target=target):
                with patch(target, side_effect=OSError('write failed')):
                    with self.assertRaises(OSError):
                        save_keys(self.path, {'down': 'KeyD'})
                self.assertEqual(load_keys(self.path), old)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])
