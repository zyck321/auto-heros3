# -*- coding: utf-8 -*-
"""play_turn must wait for each move to land (11-29 22:00).

Live: the first play_turn returned elapsed_s=0.1 after firing 28 move_hero calls - the hero never
moved because nothing waited for the previous command.  `_settle_hero` is the fix, and these checks
pin its three behaviours: returns on a tile change, gives up immediately on battle/query, and never
hangs past its timeout.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))
import mcp_server_v2 as M  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), str(detail)))


def test_returns_when_the_tile_changes() -> None:
    seen = {'n': 0}

    def reader():
        seen['n'] += 1
        tile = [7, 5, 0] if seen['n'] < 3 else [8, 5, 0]
        return {'heroes': [{'i': 0, 'tile': tile}]}

    started = time.time()
    fresh, landed = M._settle_hero(0, (7, 5, 0), timeout=2.0, state_reader=reader)
    check('settle: returned the new tile', landed == (8, 5, 0), str(landed))
    check('settle: did not wait the whole timeout', time.time() - started < 1.0,
          f'{time.time() - started:.2f}s')
    check('settle: polled more than once', seen['n'] >= 2, str(seen['n']))


def test_battle_stops_the_wait() -> None:
    def reader():
        return {'heroes': [{'i': 0, 'tile': [7, 5, 0]}], 'battle': {'active': True}}

    started = time.time()
    fresh, landed = M._settle_hero(0, (7, 5, 0), timeout=2.0, state_reader=reader)
    check('settle: battle -> no landing', landed is None, str(landed))
    check('settle: battle -> returns fast', time.time() - started < 1.0,
          f'{time.time() - started:.2f}s')


def test_query_stops_the_wait() -> None:
    def reader():
        return {'heroes': [{'i': 0, 'tile': [7, 5, 0]}], 'query': {'id': 195, 'type': 'select'}}

    fresh, landed = M._settle_hero(0, (7, 5, 0), timeout=2.0, state_reader=reader)
    check('settle: query -> no landing', landed is None, str(landed))


def test_timeout_is_respected() -> None:
    calls = {'n': 0}

    def reader():
        calls['n'] += 1
        return {'heroes': [{'i': 0, 'tile': [7, 5, 0]}]}

    started = time.time()
    fresh, landed = M._settle_hero(0, (7, 5, 0), timeout=0.3, state_reader=reader)
    elapsed = time.time() - started
    check('settle: timeout -> no landing', landed is None, str(landed))
    check('settle: timeout is bounded', 0.2 <= elapsed < 1.5, f'{elapsed:.2f}s')


def test_play_turn_uses_it() -> None:
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('wiring: play_turn calls settle after a move',
          'after_state, landed = settle(index, here)' in source, 'settle not called')
    check('wiring: settle delegates to _settle_hero',
          'return _settle_hero(hero_index, before, timeout)' in source, 'not delegated')


def main() -> int:
    test_returns_when_the_tile_changes()
    test_battle_stops_the_wait()
    test_query_stops_the_wait()
    test_timeout_is_respected()
    test_play_turn_uses_it()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
