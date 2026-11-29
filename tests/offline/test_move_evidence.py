# -*- coding: utf-8 -*-
"""move_hero evidence wording (11-29 22:02).

Live: the evidence said `hero 0 tile [6,8], target (3 4 0) (before [7 5 0])` while the bridge line
said `advanced_to=(3 7 0)`.  Two different numbers, no labels - the reader could not tell which was
the landing.  The evidence now names the state reading, the target and the bridge's path end.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))
import mcp_server_v2 as M  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), str(detail)))


def _state(hero_tile):
    return {'heroes': [{'i': 0, 'tile': list(hero_tile), 'pos': list(hero_tile)}],
            'date': {'day': 1}}


def test_not_arrived_evidence_names_the_numbers() -> None:
    before = _state([7, 5, 0])
    after = _state([6, 8, 0])
    status, evidence = M._verify_effect('move_hero', {'hero': 0, 'x': 3, 'y': 4, 'z': 0},
                                        before, after)
    check('not arrived: status submitted', status == 'submitted', status)
    check('not arrived: names the state tile', 'state_tile [6, 8, 0]' in evidence, evidence)
    check('not arrived: names the target', 'target [3, 4, 0]' in evidence, evidence)
    check('not arrived: explains advanced_to', 'advanced_to' in evidence, evidence)
    check('not arrived: no bare "tile ... (before"', 'tile [6, 8, 0], target' not in evidence,
          evidence)


def test_arrived_evidence_keeps_the_arrow() -> None:
    before = _state([7, 5, 0])
    after = _state([3, 4, 0])
    status, evidence = M._verify_effect('move_hero', {'hero': 0, 'x': 3, 'y': 4, 'z': 0},
                                        before, after)
    check('arrived: completed', status == 'completed', status)
    check('arrived: shows the move', '[7, 5, 0]->[3, 4, 0]' in evidence, evidence)


def main() -> int:
    test_not_arrived_evidence_names_the_numbers()
    test_arrived_evidence_keeps_the_arrow()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
