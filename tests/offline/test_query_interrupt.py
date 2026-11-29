# -*- coding: utf-8 -*-
"""Query = interrupt (11-29, his rule).

A dialog must come back to the caller IMMEDIATELY with readable options - not answered by the tool
and not a silent stall.  These checks pin the translation and the envelope so a refactor cannot
quietly turn "the engine is waiting for a choice" back into "the call hung".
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


CHEST = {'id': 195, 'type': 'select',
         'text': '{宝箱}\n\n搜索之后你找到一只宝箱…',
         'options': [{'index': 1, 'type': 'RESOURCE', 'sub': 6, 'value': 1500},
                     {'index': 2, 'type': 'EXPERIENCE', 'value': 1000}]}

LEVEL_UP = {'id': 196, 'type': 'level_up', 'text': 'hero levelled up',
            'options': [{'index': 0, 'type': 'SEC_SKILL', 'sub': 2, 'name': '后勤学'},
                        {'index': 1, 'type': 'SEC_SKILL', 'sub': 19, 'name': '战术'}]}


def test_chest_options_are_readable() -> None:
    described = M._describe_query(CHEST)
    meanings = [o.get('meaning') for o in described['options']]
    check('chest: id kept', described['id'] == 195, str(described))
    check('chest: gold option readable', meanings[0] == '获得 1500 金币', str(meanings))
    check('chest: exp option readable', meanings[1] == '获得 1000 经验', str(meanings))
    check('chest: hint says use option index', 'option.index' in (described.get('hint') or ''),
          str(described.get('hint')))


def test_level_up_options_are_readable() -> None:
    described = M._describe_query(LEVEL_UP)
    names = [o.get('name') for o in described['options']]
    check('level_up: names kept', names == ['后勤学', '战术'], str(names))
    check('level_up: meaning mentions the skill',
          described['options'][0].get('meaning') == '技能：后勤学', str(described['options'][0]))


def test_interrupt_envelope_carries_the_action() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / 'state.json').write_text(json.dumps({'query': CHEST}), encoding='utf-8')
        original = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            envelope = M._query_interrupt('game_act', {'ok': True, 'status': 'submitted'},
                                          {'args': {'hero': 0, 'x': 3, 'y': 4}, 'request_id': 'r1'})
        finally:
            M._dir = original  # type: ignore[assignment]
    check('interrupt: status is interrupted_query',
          (envelope or {}).get('status') == 'interrupted_query', str(envelope)[:120])
    check('interrupt: query translated', (envelope or {}).get('query', {}).get('id') == 195,
          str((envelope or {}).get('query'))[:120])
    check('interrupt: the interrupted action is echoed',
          (envelope or {}).get('interrupted_action', {}).get('args') == {'hero': 0, 'x': 3, 'y': 4},
          str((envelope or {}).get('interrupted_action')))
    # Live 11-29 23:03: re-sending the SAME request_id returned the stored result
    # (deduplicated=true, seq unchanged) instead of continuing - the hint must say so.
    resume_text = (envelope or {}).get('resume') or ''
    check('interrupt: resume explains a NEW request_id is needed',
          '新的' in resume_text and 'deduplicated' in resume_text, resume_text)
    check('interrupt: ok is False so callers cannot mistake it for success',
          (envelope or {}).get('ok') is False, str((envelope or {}).get('ok')))


def test_no_query_means_no_interrupt() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / 'state.json').write_text(json.dumps({'query': None}), encoding='utf-8')
        original = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            envelope = M._query_interrupt('game_act', {'ok': True, 'status': 'completed'}, {})
        finally:
            M._dir = original  # type: ignore[assignment]
    check('no query: no envelope', envelope is None, str(envelope))


def test_answer_is_exempt_and_wiring_exists() -> None:
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('wiring: wrapper asks for an interrupt',
          '_query_interrupt(tool, outcome, kwargs)' in source, 'missing call')
    check('wiring: no dead answer exemption',
          "if tool == 'answer':" not in source, 'dead exemption still present')
    check('wiring: ledger records the interrupt', "'status': 'interrupted_query'" in source,
          'no ledger line')



def test_yes_no_gets_options() -> None:
    """Live 11-29 23:51: yes_no arrived with options=[], the caller skipped it, day never advanced."""
    query = {'id': 7, 'type': 'yes_no',
             'text': '因为畏惧你的武力，高级精怪开始四处逃散，你是否要追赶它们？',
             'can_cancel': True, 'options': []}
    described = M._describe_query(query)
    opts = described.get('options') or []
    check('yes_no: synthesized two choices', len(opts) == 2, str(opts))
    check('yes_no: 1 = 是', (opts[0]['index'], opts[0]['meaning']) == (1, '是'), str(opts[0]))
    check('yes_no: 0 = 否', (opts[1]['index'], opts[1]['meaning']) == (0, '否'), str(opts[1]))
    check('yes_no: hint tells the value', '1' in (described.get('hint') or '')
          and '0' in (described.get('hint') or ''), str(described.get('hint')))

def main() -> int:
    test_chest_options_are_readable()
    test_level_up_options_are_readable()
    test_interrupt_envelope_carries_the_action()
    test_no_query_means_no_interrupt()
    test_answer_is_exempt_and_wiring_exists()
    test_yes_no_gets_options()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
