"""Space Live keyboard preferences. Importing this module performs no I/O."""

import json
import os
from pathlib import Path
import string
from tempfile import NamedTemporaryFile


ACTIONS = frozenset("""
    forward back left right up down fineUp fineDown pitchUp pitchDown
    rollMinus rollPlus open close slow normal fast manual stop
    wristRotate wristExpand auxRotate auxExpand recenter bindings
""".split())

_CODES = {
    *(f'Key{letter}' for letter in string.ascii_uppercase),
    *(f'Digit{n}' for n in range(10)),
    *(f'Numpad{n}' for n in range(10)),
    *(f'F{n}' for n in range(1, 13)),
    'NumpadEnter', 'NumpadAdd', 'NumpadSubtract', 'NumpadMultiply',
    'NumpadDivide', 'NumpadDecimal', 'ArrowUp', 'ArrowDown', 'ArrowLeft',
    'ArrowRight', 'Enter', 'Space', 'Backspace', 'Delete', 'Insert', 'Home',
    'End', 'PageUp', 'PageDown', 'BracketLeft', 'BracketRight', 'Backquote',
    'Minus', 'Equal', 'Backslash', 'Semicolon', 'Quote', 'Comma', 'Period', 'Slash',
}


def _validate(values):
    if not isinstance(values, dict):
        raise ValueError('快捷键配置必须是对象')
    used = set()
    for action, key in values.items():
        if action not in ACTIONS:
            raise ValueError('未知快捷键动作')
        if not isinstance(key, str):
            raise ValueError('快捷键必须是字符串')
        if key == 'Escape':
            if action != 'stop':
                raise ValueError('Esc 仅用于停止控制')
        elif key.removeprefix('Shift+') not in _CODES:
            raise ValueError('不支持该快捷键')
        if key in used:
            raise ValueError('快捷键重复')
        used.add(key)
    return values


def _unique_actions(pairs):
    # Plain json.loads silently discards earlier entries for a repeated action.
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('快捷键动作重复')
    return values


def load_keys(path: Path) -> dict:
    """Read a full or partial mapping. Missing preferences mean defaults."""
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return {}
    try:
        return _validate(json.loads(raw, object_pairs_hook=_unique_actions))
    except RecursionError as exc:
        raise ValueError('快捷键配置不能含有嵌套结构') from exc


def save_keys(path: Path, values: dict) -> None:
    """Validate first, then atomically replace the file in its own directory."""
    data = json.dumps(_validate(values), indent=2, sort_keys=True) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                             prefix=f'.{path.name}.', delete=False)
    staging = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
