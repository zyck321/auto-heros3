# -*- coding: utf-8 -*-
"""Visited-object ledger (11-29 22:33).

The engine list keeps a windmill/water wheel after it was used, so the agent picked and walked to
the same ones every day (day 10-16 of the Argonce run).  `_note_visited` records objects a hero
actually stands on, per run; `game_brief` then marks them `visited: true` with the day.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))
import mcp_server_v2 as M  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), str(detail)))


def _state(hero_tile, objects):
    return {'date': {'day': 5},
            'heroes': [{'i': 0, 'tile': list(hero_tile), 'pos': list(hero_tile)}],
            'objects': objects}


def test_marks_the_object_under_the_hero() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            objects = [{'id': 11, 'kind': 'rewardable', 'name': '风车', 'tile': [11, 12, 0]},
                       {'id': 12, 'kind': 'rewardable', 'name': '水车', 'tile': [15, 9, 0]}]
            visited = M._note_visited(_state([11, 12], objects))
            check('visited: standing object recorded', '11' in visited, str(visited))
            check('visited: other object not recorded', '12' not in visited, str(visited))
            again = M._note_visited(_state([11, 12], objects))
            check('visited: second call is idempotent', again == visited, str(again))
            # a second day on the same tile must not overwrite the first day
            moved = _state([11, 12], objects)
            moved['date']['day'] = 9
            M._note_visited(moved)
            stored = M._load_visited()
            check('visited: first day kept', stored['11']['day'] == 5, str(stored.get('11')))
        finally:
            M._dir = original_dir  # type: ignore[assignment]


def test_no_hero_tile_is_safe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            visited = M._note_visited({'heroes': [], 'objects': [{'id': 1, 'tile': [1, 1, 0]}]})
            check('visited: no heroes -> empty, no crash', visited == {}, str(visited))
        finally:
            M._dir = original_dir  # type: ignore[assignment]


def test_brief_marks_visited() -> None:
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('wiring: game_brief refreshes the ledger', 'visited_map = _note_visited(st)' in source,
          'not refreshed')
    check('wiring: objects carry visited', "entry['visited'] = True" in source, 'not marked')
    check('wiring: every mutation refreshes the ledger',
          '_note_visited_from_file()' in source, 'no post-action hook')




def test_weekly_objects_come_back() -> None:
    """A windmill says "下周再来吧": after 7 days the visited flag must not hide it."""
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('weekly: types listed', "_WEEKLY_RESET_TYPES = frozenset({'windmill'" in source,
          'no weekly set')
    check('weekly: type recorded', "'type': obj.get('type')" in source, 'type not stored')
    check('weekly: 7-day check present', 'age >= 7' in source, 'no age check')
    check('weekly: stale flag explained', '上周去过，这周已经刷新，可以再去' in source,
          'no explanation')
    check('weekly: windmill and water wheel covered',
          "'windmill'" in source and "'waterWheel'" in source, 'missing types')


def test_heroes_are_not_rewards() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            objects = [
                {'id': 14, 'kind': 'hero', 'name': '威尔斯凯', 'tile': [34, 26, 0]},
                {'id': 42, 'kind': 'rewardable', 'type': 'windmill', 'name': '风车',
                 'tile': [43, 25, 0]},
            ]
            visited = M._note_visited(_state([43, 25], objects))
            check('skip: hero object not recorded', '14' not in visited, str(visited))
            check('skip: windmill still recorded', '42' in visited, str(visited))
        finally:
            M._dir = original_dir  # type: ignore[assignment]
            M._RUNTIME.lease_token = None

def main() -> int:
    test_marks_the_object_under_the_hero()
    test_no_hero_tile_is_safe()
    test_brief_marks_visited()
    test_weekly_objects_come_back()
    test_heroes_are_not_rewards()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
