"""Automatic reruns cover only hosted runners that never came online."""
import itertools
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
R = runpy.run_path(str(ROOT / 'scripts/rerun-unacquired.py'))
C = runpy.run_path(str(ROOT / 'scripts/ci-contract.py'))
LOST = [{'annotation_level': 'failure',
         'message': 'The job was not acquired by Runner of type hosted even after multiple attempts'},
        {'annotation_level': 'notice',
         'message': 'Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times.'}]
IDS = itertools.count(100)


def job(name, conclusion='success', runner=True, **fields):
    value = dict(id=next(IDS), name=name, conclusion=conclusion, runner_id=7 if runner else 0,
                 runner_name='GitHub Actions 7' if runner else '', steps=[{'name': 'Set up job'}] if runner else [])
    value.update(fields)
    return value


def lost(name='test (macos-26)', **fields):
    return job(name, 'cancelled', runner=False, **fields)


def load(path):
    raw = subprocess.check_output(['ruby', '-ryaml', '-rjson', '-e',
        'puts JSON.generate(YAML.load_file(ARGV.fetch(0), aliases: true))', str(path)], text=True)
    return json.loads(raw)


class RerunTests(unittest.TestCase):
    def decide(self, jobs, attempt=1, latest=None, conclusion='failure', status='completed', notes=LOST):
        run = dict(status=status, conclusion=conclusion, run_attempt=latest or attempt)
        asked = []
        def annotations(item):
            asked.append(item['name'])
            return notes
        result = R['decide'](run, attempt, jobs, annotations)
        return result, asked

    def test_unacquired_jobs_and_their_gate_are_rerun(self):
        jobs = [job('docs'), lost('native (macos-26, 26)'), lost('artifacts (macos-26)'),
                job('musl (22)', 'skipped'), job('validation', 'failure')]
        (rerun, reason), asked = self.decide(jobs)
        self.assertTrue(rerun, reason)
        self.assertIn('artifacts (macos-26), native (macos-26, 26)', reason)
        # Annotations are read only for jobs without a runner.
        self.assertEqual(sorted(asked), ['artifacts (macos-26)', 'native (macos-26, 26)'])
        self.assertTrue(self.decide([lost(), job('distribution-validation', 'failure')])[0][0])
        self.assertTrue(self.decide(jobs, attempt=3)[0][0])

    def test_each_unacquired_condition_is_required(self):
        # Every case keeps one genuine unacquired job, so only the broken job can block the rerun.
        broken = {
            'started job cancelled': job('static', 'cancelled'),
            'conclusion failure without runner': job('static', 'failure', runner=False),
            'runner id without name': lost('static', runner_id=9),
            'runner name without id': lost('static', runner_name='GitHub Actions 9'),
            'steps without runner': lost('static', steps=[{'name': 'Set up job'}]),
            'duplicate name with a real failure': job('test (macos-26)', 'failure'),
        }
        for conclusion in ('failure', 'timed_out', 'startup_failure', 'action_required', 'stale', None):
            broken[f'conclusion {conclusion}'] = job('static', conclusion)
        for label, extra in broken.items():
            with self.subTest(label):
                (rerun, reason), _ = self.decide([lost(), extra, job('validation', 'failure')])
                self.assertFalse(rerun, reason)
                self.assertIn('other than unacquired', reason)

    def test_other_cancellations_and_gates_alone_are_not_rerun(self):
        manual = [{'annotation_level': 'failure', 'message': 'The operation was canceled.'}]
        for label, jobs, notes in [('manual or concurrency cancel', [lost(), job('validation', 'failure')], manual),
                                   ('only the gate failed', [job('validation', 'failure')], LOST),
                                   ('gate itself never acquired', [lost('validation')], LOST)]:
            with self.subTest(label):
                (rerun, reason), _ = self.decide(jobs, notes=notes)
                self.assertFalse(rerun, reason)

    def test_attempt_and_run_state_limits(self):
        jobs = [lost(), job('validation', 'failure')]
        for kwargs, expected in [(dict(attempt=4), 'limit'), (dict(attempt=1, latest=2), 'not the latest'),
                                 (dict(conclusion='success'), 'completed/success'),
                                 (dict(conclusion='cancelled'), 'completed/cancelled'),
                                 (dict(status='in_progress'), 'in_progress/failure')]:
            with self.subTest(kwargs):
                (rerun, reason), asked = self.decide(jobs, **kwargs)
                self.assertFalse(rerun)
                self.assertIn(expected, reason)
                self.assertEqual(asked, [])

    def run_main(self, run, pages, *extra):
        calls = []
        def gh(*args):
            calls.append(args)
            path = args[-1]
            if path.endswith('/annotations?per_page=100'):
                return LOST
            if '/jobs?' in path:
                return {'jobs': pages[int(path.rsplit('page=', 1)[1]) - 1]}
            if args[0] == '-X':
                return None
            return run
        argv = ['rerun', '--repository', 'owner/repo', '--run-id', '5', '--attempt', '1', *extra]
        with mock.patch.dict(R['main'].__globals__, gh=gh), mock.patch.object(sys, 'argv', argv), \
                mock.patch('builtins.print'):
            R['main']()
        return calls

    def test_main_paginates_and_posts_only_for_a_real_rerun(self):
        run = dict(status='completed', conclusion='failure', run_attempt=1)
        pages = [[job(f'unit {index}') for index in range(99)] + [lost()], [job('validation', 'failure')]]
        calls = self.run_main(run, pages)
        self.assertEqual([args[-1] for args in calls if '/jobs?' in args[-1]],
                         ['repos/owner/repo/actions/runs/5/attempts/1/jobs?per_page=100&page=1',
                          'repos/owner/repo/actions/runs/5/attempts/1/jobs?per_page=100&page=2'])
        self.assertEqual(calls[-1], ('-X', 'POST', 'repos/owner/repo/actions/runs/5/rerun-failed-jobs'))
        self.assertNotIn('-X', [args[0] for args in self.run_main(run, pages, '--dry-run')])
        self.assertNotIn('-X', [args[0] for args in self.run_main(run, [[lost(), job('static', 'failure')]])])

    def test_workflow_listens_to_this_repository_ci_with_least_privilege(self):
        workflow = load(ROOT / '.github/workflows/rerun-unacquired.yml')
        trigger = workflow.get('on', workflow.get(True, workflow.get('true')))['workflow_run']
        self.assertEqual(trigger['types'], ['completed'])
        self.assertEqual(workflow['permissions'], {})
        rerun = workflow['jobs']['rerun']
        self.assertEqual(rerun['if'], "github.event.workflow_run.conclusion == 'failure'")
        self.assertEqual(rerun['permissions'], {'actions': 'write', 'checks': 'read', 'contents': 'read'})
        checkout = rerun['steps'][0]
        self.assertTrue(checkout['uses'].startswith('actions/checkout@'))
        self.assertIs(checkout['with']['persist-credentials'], False)
        repository = 'releaseway/' + ROOT.name
        files = [C['WORKFLOWS'][repository]] + (['distribution.yml'] if ROOT.name == 'actions' else [])
        for name in files:
            ci = load(ROOT / '.github/workflows' / name)
            with self.subTest(name):
                self.assertIn(ci['name'], trigger['workflows'])
                gates = {key for key, definition in ci['jobs'].items() if definition.get('if') == 'always()'}
                self.assertTrue(gates)
                # Gates must be the only jobs whose failure may accompany an automatic rerun.
                self.assertLessEqual(gates, R['GATES'])
                self.assertTrue(all(ci['jobs'][key].get('name', key) == key for key in gates))
                others = {definition.get('name', key) for key, definition in ci['jobs'].items() if key not in gates}
                self.assertFalse(R['GATES'] & (others | (set(ci['jobs']) - gates)))


if __name__ == '__main__':
    unittest.main()
