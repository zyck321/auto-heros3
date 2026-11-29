# -*- coding: utf-8 -*-
"""Army power = count * engine AI value (11-29 23:50)."""
from __future__ import annotations
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))
from auto_heros3.observation import digest as D

RESULTS = []
def check(name, ok, detail=''):
    RESULTS.append((name, bool(ok), str(detail)))

def test_weighting():
    army = [{'creature': 14, 'count': 38, 'ai_value': 40},    # tier 1
            {'creature': 21, 'count': 4, 'ai_value': 300}]    # higher tier
    check('power: count * ai_value', D._army_power(army) == 38 * 40 + 4 * 300, str(D._army_power(army)))
    check('power: raw counts would mislead', 38 + 4 < D._army_power(army) , 'not weighted')
    check('power: no ai_value -> None', D._army_power([{'count': 5}]) is None, 'invented a value')
    check('power: empty -> None', D._army_power([]) is None, 'zero not None')

def test_brief_has_power():
    hero = {'i': 0, 'name': 'H', 'pos': [1, 1, 0], 'movement': 100,
            'army': [{'slot': 0, 'creature': 14, 'count': 10, 'ai_value': 40}],
            'tile': [1, 1, 0]}
    entry = D._hero_brief(hero)
    check('brief: power present', entry.get('power') == 400, str(entry.get('power')))
    check('brief: army count unchanged', entry.get('army') == 10, str(entry.get('army')))

def main():
    test_weighting(); test_brief_has_power()
    bad = 0
    for n, ok, d in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + n + (f'  ({d})' if d else ''))
        bad += 0 if ok else 1
    print(f'{len(RESULTS) - bad}/{len(RESULTS)} checks passed')
    return 1 if bad else 0

if __name__ == '__main__':
    raise SystemExit(main())
