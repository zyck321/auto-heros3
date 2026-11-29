# -*- coding: utf-8 -*-
"""town_info summary (11-29 22:06).

The engine dump has three columns that must be ANDed to answer "what can I build today":
`state` ({code,name}), `can_build`, `affordable`.  The first attempt filtered on state == 'allowed'
and got an empty list, which cost a wasted turn.  `buildable_now` / `buildable_now_names` /
`blocked_now` are pinned here.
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


DUMP = {'buildings': [
    {'id': 0, 'name': '魔法行会', 'built': True, 'can_build': False,
     'state': {'code': 4, 'name': 'already_present'}, 'affordable': True},
    {'id': 12, 'name': '议会', 'built': False, 'can_build': True,
     'state': {'code': 0, 'name': 'allowed'}, 'affordable': True},
    {'id': 34, 'name': '树人拱门', 'built': False, 'can_build': False,
     'state': {'code': 2, 'name': 'no_resources'}, 'affordable': False},
    {'id': 39, 'name': '高级木屋', 'built': False, 'can_build': False,
     'state': {'code': 5, 'name': 'cant_build_today'}, 'affordable': True},
]}


def test_summary() -> None:
    summary = M._summarize_town(DUMP)
    check('summary: only the affordable+buildable row', summary['buildable_now'] == [12],
          str(summary['buildable_now']))
    check('summary: names line up', summary['buildable_now_names'] == ['议会'],
          str(summary['buildable_now_names']))
    blocked = {entry['id']: entry['why'] for entry in summary['blocked_now']}
    check('summary: already present explains itself', blocked.get(0) == 'already_present',
          str(blocked.get(0)))
    check('summary: no resources explains itself', blocked.get(34) == 'no_resources',
          str(blocked.get(34)))
    check('summary: one building per day explains itself', blocked.get(39) == 'cant_build_today',
          str(blocked.get(39)))
    check('summary: buildable row is not in blocked', 12 not in blocked, str(blocked))


def test_empty_dump_is_safe() -> None:
    summary = M._summarize_town({})
    check('empty: no crash', summary == {'buildable_now': [], 'buildable_now_names': [],
                                         'blocked_now': []}, str(summary))


def test_wiring() -> None:
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('wiring: town_info uses the summary', "data.update(_summarize_town(data))" in source,
          'summary not wired')


def main() -> int:
    test_summary()
    test_empty_dump_is_safe()
    test_wiring()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
