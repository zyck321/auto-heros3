# -*- coding: utf-8 -*-
"""A finished game must refuse new actions (11-29 23:25).

Live: after `status=LOSER` ("你所有的英雄都背叛了你") six end_turn calls all answered
`submitted`, so a caller could keep waiting for a day that will never come.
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


def _with_status(status, action='end_turn'):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / 'state.json').write_text(json.dumps({'status': status}), encoding='utf-8')
        original = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            return M._game_over_error(action)
        finally:
            M._dir = original  # type: ignore[assignment]


def test_terminal_statuses_refuse() -> None:
    for status in ('LOSER', 'WINNER', 'loser'):
        error = _with_status(status)
        check(f'game_over: {status} refused',
              (error or {}).get('error') == 'game_over' and (error or {}).get('sent') is False,
              str(error))
        check(f'game_over: {status} does not claim success',
              (error or {}).get('ok') is False, str((error or {}).get('ok')))


def test_ingame_passes() -> None:
    check('game_over: INGAME allowed', _with_status('INGAME') is None, 'blocked while playing')
    check('game_over: empty status allowed', _with_status('') is None, 'blocked with no status')


def test_unreadable_state_is_not_a_refusal() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            check('game_over: missing state file is not a refusal',
                  M._game_over_error('end_turn') is None, 'refused without evidence')
        finally:
            M._dir = original  # type: ignore[assignment]


def test_wiring() -> None:
    source = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('wiring: game_act asks before sending',
          'game_over = _game_over_error(cmd)' in source, 'gate not wired')
    check('wiring: gate runs before the lease check',
          source.index('game_over = _game_over_error(cmd)') < source.index('_require_lease()',
                                                                          source.index('game_over = _game_over_error(cmd)')),
          'order wrong')


def main() -> int:
    test_terminal_statuses_refuse()
    test_ingame_passes()
    test_unreadable_state_is_not_a_refusal()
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
