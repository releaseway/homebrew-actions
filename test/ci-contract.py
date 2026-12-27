"""CI role, mode selection and aggregate regression checks."""
import copy
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
C = runpy.run_path(str(ROOT / 'scripts/ci-contract.py'))
G = runpy.run_path(str(ROOT / 'scripts/ci-gate.py'))
M = runpy.run_path(str(ROOT / 'scripts/ci-mode.py'))
F = runpy.run_path(str(ROOT / 'test/release-reuse.py'))


class CiTests(unittest.TestCase):
    def test_documentation_checks_syntax_and_local_files_without_prose_matching(self):
        checker = runpy.run_path(str(ROOT / 'scripts/check-docs.py'))
        function = checker['verify']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            function.__globals__['ROOT'] = root
            (root / 'existing.md').write_text('target')
            guide = root / 'guide.md'
            fence = chr(96) * 3
            guide.write_text('Any new title\n\n[Link](existing.md)\n' + fence + 'yaml\nkey: value\n' + fence + '\n')
            function(guide)
            guide.write_text(fence + 'yaml\nkey: [unterminated\n' + fence + '\n')
            with self.assertRaises(ValueError):
                function(guide)
            guide.write_text('[Broken](missing.md)')
            with self.assertRaises(ValueError):
                function(guide)

    def test_mode_recomputes_authentication_and_input_equivalence(self):
        fixture = F['ReuseTests']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        tools = M['choose'].__globals__['R']
        original = tools['load_anchor']
        tools['load_anchor'] = lambda *a: fixture.anchor
        try:
            self.assertEqual(M['choose'](fixture.repository, fixture.b, fixture.root)['mode'], 'docs')
            self.assertEqual(M['choose'](fixture.repository, fixture.b, fixture.root, True)['mode'], 'full')
            tools['load_anchor'] = lambda *a: (_ for _ in ()).throw(ValueError('no authenticated baseline'))
            self.assertEqual(M['choose'](fixture.repository, fixture.b, fixture.root)['mode'], 'full')
        finally:
            tools['load_anchor'] = original

    def test_skipped_full_is_only_acceptable_in_documentation_mode(self):
        needs = dict(inputs=dict(result='success'), docs=dict(result='success'), static=dict(result='skipped'))
        G['verify']('docs', needs)
        with self.assertRaises(ValueError):
            G['verify']('full', needs)
        for mode in ('docs', 'full', ''):
            with self.assertRaises(ValueError):
                G['verify'](mode, dict(needs, docs=dict(result='failure')))

    def test_gate_reports_each_blocking_job_and_result(self):
        needs = dict(inputs=dict(result='success'), docs=dict(result='failure'),
                     runtime=dict(result='cancelled'), static=dict(result='skipped'))
        with self.assertRaisesRegex(ValueError, r'docs=failure, runtime=cancelled, static=skipped'):
            G['verify']('full', needs)
        with self.assertRaisesRegex(ValueError, r'docs=failure, runtime=cancelled\)$'):
            G['verify']('docs', needs)
        with self.assertRaisesRegex(ValueError, r'docs=unreported, inputs=unreported'):
            G['verify']('full', {})
        with self.assertRaisesRegex(ValueError, r'inputs=cancelled'):
            G['verify']('', {'inputs': {'result': 'cancelled'}})

    def test_ci_attempt_change_and_missing_full_coverage_are_rejected(self):
        fixture = F['ReuseTests']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ci = fixture.ci
        module = dict(BUNDLE=F['B'], require_ci=lambda *a: ci['run'], pages=lambda *a: iter(ci['jobs']),
                      api_json=lambda *a: dict(ci['run'], run_attempt=2))
        with patch('runpy.run_path', return_value=module), self.assertRaisesRegex(ValueError, 'changed'):
            C['collect'](fixture.repository, fixture.a, 'full')
        bad = copy.deepcopy(ci)
        bad['jobs'] = [job for job in bad['jobs'] if job['name'] != 'musl (26)']
        with self.assertRaises(ValueError):
            C['verify'](bad, fixture.repository, fixture.a, 'full')
        bad = copy.deepcopy(ci)
        bad['run']['event'] = 'pull_request'
        with self.assertRaises(ValueError):
            C['verify'](bad, fixture.repository, fixture.a, 'full')

    def test_stable_aggregate_covers_every_job_and_tags_have_separate_workflow(self):
        workflow = 'check.yml' if ROOT.name == 'npm-actions' else 'test.yml'
        def load(name):
            raw = subprocess.check_output(['ruby', '-ryaml', '-rjson', '-e',
                'puts JSON.generate(YAML.load_file(ARGV.fetch(0), aliases: true))',
                str(ROOT / '.github/workflows' / name)], text=True)
            return json.loads(raw)
        model = load(workflow)
        triggers = model.get('on', model.get('true'))
        self.assertIn('branches', triggers['push'])
        self.assertNotIn('paths-ignore', triggers['push'])
        gate = model['jobs']['validation']
        self.assertEqual(gate.get('name', 'validation'), 'validation')
        self.assertEqual(gate['if'], 'always()')
        self.assertEqual(set(gate['needs']), set(model['jobs']) - {'validation'})
        tag = load('tag.yml')
        self.assertEqual(len(tag['jobs']), 1)
        self.assertIn('tags', tag.get('on', tag.get('true'))['push'])
        self.assertNotIn('pnpm test', json.dumps(tag))

    def test_workflow_runners_match_the_current_contract_role_set(self):
        label = re.compile(r'(?:ubuntu|macos|windows)-[0-9][0-9a-z.-]*')
        def matrix_labels(value):
            if isinstance(value, dict):
                return {item for child in value.values() for item in matrix_labels(child)}
            if isinstance(value, list):
                return {item for child in value for item in matrix_labels(child)}
            if isinstance(value, str) and 'github.event_name' in value:
                # Release approval reads push CI, so only pull requests may swap the macOS runner.
                choice = re.fullmatch(r"\$\{\{ fromJSON\(github\.event_name == 'pull_request' && '(.+)' \|\| '(.+)'\) \}\}", value)
                self.assertIsNotNone(choice, value)
                pull_request, push = map(json.loads, choice.groups())
                self.assertEqual(pull_request, ['macos-15-intel' if item.startswith('macos-') else item for item in push])
                return matrix_labels(push)
            return {value} if isinstance(value, str) and label.fullmatch(value) else set()
        repository = 'releaseway/' + ROOT.name
        workflows = {'actions': [None, 'distribution.yml'], 'npm-actions': [None], 'homebrew-actions': [None]}
        for workflow in workflows[ROOT.name]:
            name = workflow or ('check.yml' if ROOT.name == 'npm-actions' else 'test.yml')
            raw = subprocess.check_output(['ruby', '-ryaml', '-rjson', '-e',
                'puts JSON.generate(YAML.load_file(ARGV.fetch(0), aliases: true))',
                str(ROOT / '.github/workflows' / name)], text=True)
            observed = matrix_labels([job.get('strategy', {}).get('matrix', {}) for job in json.loads(raw)['jobs'].values()])
            expected = {item for job in C['required_jobs'](repository, 'full', workflow) for item in label.findall(job)}
            if ROOT.name == 'npm-actions':
                # Static matrices stay within the contract; the native matrix is generated from the CI matrix script.
                self.assertLessEqual(observed, expected, name)
                observed = set(runpy.run_path(str(ROOT / 'scripts/ci-matrix.py'))['RUNNERS'])
            self.assertEqual(observed, expected, name)

    def test_release_checks_evidence_before_it_creates_a_tag(self):
        raw = subprocess.check_output(['ruby', '-ryaml', '-rjson', '-e',
            'puts JSON.generate(YAML.load_file(ARGV.fetch(0), aliases: true))',
            str(ROOT / '.github/workflows/release.yml')], text=True)
        steps = json.loads(raw)['jobs']['release']['steps']
        modes = [step.get('with', {}).get('mode') for step in steps]
        check = next(i for i, step in enumerate(steps) if 'verify-release-evidence.py' in step.get('run', ''))
        create, resolve = modes.index('tag'), modes.index('resolve')
        self.assertTrue(check < create < resolve)
        for index in (check, create):
            self.assertEqual(steps[index]['if'], "inputs.commit != ''")
            self.assertNotIn('continue-on-error', steps[index])
        for index in (create, resolve):
            self.assertEqual(steps[index]['with']['tag'], '${{ inputs.tag }}')
            self.assertEqual(steps[index]['with']['commit'], '${{ inputs.commit }}')
        good = dict(RELEASE_TAG='v1.2.3', CANDIDATE='a' * 40)
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / 'python3'
            fake.write_text('#!/bin/sh\necho "$1 $CANDIDATE" >> "$CALLS"\nexit "$CODE"\n')
            fake.chmod(0o755)
            git = Path(directory) / 'git'
            git.write_text('#!/bin/sh\n[ "$*" = "diff --quiet $CANDIDATE origin/main -- .github/workflows" ] || exit 9\nexit "${SAME:-0}"\n')
            git.chmod(0o755)
            def run(code='0', **values):
                calls = Path(directory) / 'calls'
                calls.write_text('')
                env = dict(good, PATH=directory + ':/usr/bin:/bin', CALLS=str(calls), CODE=code, ACCEPTANCE_RUNS='1,2',
                           DISTRIBUTION_RUN='', GITHUB_REPOSITORY='releaseway/' + ROOT.name)
                result = subprocess.run(['bash', '-c', steps[check]['run']], env=dict(env, **values), capture_output=True)
                return result.returncode, calls.read_text()
            self.assertEqual(run(), (0, 'scripts/verify-release-evidence.py ' + 'a' * 40 + '\n'))
            self.assertEqual(run(ACCEPTANCE_RUNS=''), (0, '-c ' + 'a' * 40 + '\n'))
            self.assertNotEqual(run(code='1')[0], 0)
            self.assertNotEqual(run(code='1', ACCEPTANCE_RUNS='')[0], 0)
            for bad in (dict(RELEASE_TAG='v1.2.3-rc.1'), dict(RELEASE_TAG='1.2.3'), dict(CANDIDATE='main'), dict(CANDIDATE='A' * 40), dict(SAME='1')):
                code, calls = run(**bad)
                self.assertNotEqual(code, 0)
                self.assertEqual(calls, '')

if __name__ == '__main__':
    unittest.main()
