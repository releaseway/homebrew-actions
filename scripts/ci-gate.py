"""Aggregate the selected CI path without skipped required checks."""
import json
import os


def verify(mode, needs):
    results = {name: job.get('result', 'unreported') for name, job in needs.items()}
    if mode not in ('docs', 'full'):
        inputs = results.get('inputs', 'unreported')
        raise ValueError(f'CI mode missing or unsupported (inputs={inputs})')
    required = {'inputs', 'docs'}
    if mode == 'full':
        required.update(results)
    blocked = {name: results.get(name, 'unreported') for name in required if results.get(name) != 'success'}
    blocked.update((name, result) for name, result in results.items() if result in ('failure', 'cancelled'))
    if blocked:
        detail = ', '.join(f'{name}={result}' for name, result in sorted(blocked.items()))
        raise ValueError(f'Required {mode} CI work is incomplete or unsuccessful ({detail})')


if __name__ == '__main__':
    try:
        verify(os.environ['CI_MODE'], json.loads(os.environ['CI_NEEDS']))
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print('Selected CI path completed')
