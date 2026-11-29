# -*- coding: utf-8 -*-
"""Enemy hero tracking (11-29, his standing rule).

Each turn must answer two questions: where are the visible enemy heroes, and did they move since
last look.  These checks pin the snapshot/delta logic so "moved" is computed from stored state and
never guessed.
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


def _state(*enemies):
    objects = [{'kind': 'hero', 'id': e['id'], 'name': e['name'], 'owner': 1,
                'level': 2, 'tile': e['tile'], 'army': e['army']} for e in enemies]
    objects.append({'kind': 'hero', 'id': 99, 'name': '我方', 'owner': 0, 'tile': [1, 1, 0],
                    'army': [{'creature': 0, 'count': 5}]})
    return {'date': {'day': 4}, 'objects': objects}


def test_snapshot_keeps_only_enemies() -> None:
    snap = M._enemy_snapshot(_state({'id': 7, 'name': '敌将A', 'tile': [10, 10, 0],
                                     'army': [{'creature': 3, 'count': 12}]}))
    check('snapshot: own hero excluded', '99' not in snap, str(list(snap)))
    check('snapshot: enemy kept by id', '7' in snap, str(list(snap)))
    check('snapshot: army total summed', snap['7']['total'] == 12, str(snap['7']))
    check('snapshot: tile normalized to ints', snap['7']['tile'] == [10, 10, 0], str(snap['7']['tile']))


def test_delta_reports_movement_and_army() -> None:
    before = M._enemy_snapshot(_state(
        {'id': 7, 'name': '敌将A', 'tile': [10, 10, 0], 'army': [{'creature': 3, 'count': 12}]},
        {'id': 8, 'name': '敌将B', 'tile': [20, 20, 0], 'army': [{'creature': 1, 'count': 5}]}))
    after = M._enemy_snapshot(_state(
        {'id': 7, 'name': '敌将A', 'tile': [11, 12, 0], 'army': [{'creature': 3, 'count': 12}]},
        {'id': 9, 'name': '敌将C', 'tile': [30, 30, 0], 'army': [{'creature': 2, 'count': 7}]}))
    delta = M._enemy_delta(before, after)
    check('delta: A reported as moved', [m['id'] for m in delta['moved']] == [7],
          str(delta['moved']))
    check('delta: move keeps from/to', delta['moved'][0]['from'] == [10, 10, 0]
          and delta['moved'][0]['to'] == [11, 12, 0], str(delta['moved'][0]))
    check('delta: B reported gone', [g['id'] for g in delta['gone']] == [8], str(delta['gone']))
    check('delta: C reported appeared', [a['id'] for a in delta['appeared']] == [9],
          str(delta['appeared']))
    check('delta: no army change inventend', delta['army_changed'] == [], str(delta['army_changed']))


def test_army_change_is_reported() -> None:
    before = M._enemy_snapshot(_state({'id': 7, 'name': 'A', 'tile': [1, 1, 0],
                                       'army': [{'creature': 3, 'count': 10}]}))
    after = M._enemy_snapshot(_state({'id': 7, 'name': 'A', 'tile': [1, 1, 0],
                                      'army': [{'creature': 3, 'count': 26}]}))
    delta = M._enemy_delta(before, after)
    # power_was/power_now were added 11-29 23:5x; absent ai_value must stay None, not 0
    grown = delta['army_changed']
    check('delta: army growth reported',
          len(grown) == 1 and grown[0]['was'] == 10 and grown[0]['now'] == 26, str(grown))
    check('delta: no ai_value -> power unknown',
          grown[0].get('power_was') is None and grown[0].get('power_now') is None, str(grown[0]))
    check('delta: same tile is not "moved"', delta['moved'] == [], str(delta['moved']))


def test_tool_is_registered() -> None:
    names = [t.name for t in M.mcp._tool_manager.list_tools()]
    check('tool: enemy_heroes registered', 'enemy_heroes' in names, str(names[:5]))
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('tool: snapshot is per run', "'enemy_track_'" in source, 'track file name missing')


def main() -> int:
    test_snapshot_keeps_only_enemies()
    test_delta_reports_movement_and_army()
    test_army_change_is_reported()
    test_tool_is_registered()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
