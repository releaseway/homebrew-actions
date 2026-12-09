"""Rerun failed jobs only when every failure is a hosted runner that never came online.

GitHub cancels a job after about 15 minutes when its assigned hosted machine never
comes online (actions/runner-images#15291). Such a job has no runner, no steps and a
"not acquired" annotation. Real failures and manual cancellations are never retried.
"""
import argparse
import json
import subprocess

# Aggregate gates (`if: always()`) fail when a job they need was cancelled.
GATES = frozenset({'validation', 'distribution-validation'})
# Attempts 1-3 may trigger an automatic rerun; at most three reruns per run.
MAX_ATTEMPT = 4
NOT_ACQUIRED = 'was not acquired by Runner'
PASSED = frozenset({'success', 'skipped', 'neutral'})


def unacquired(job, annotations):
    """`annotations` is called only for jobs that never received a runner."""
    return (job.get('conclusion') == 'cancelled' and not job.get('runner_name')
            and not job.get('runner_id') and not job.get('steps')
            and any(NOT_ACQUIRED in str(note.get('message', '')) for note in annotations(job)))


def decide(run, attempt, jobs, annotations):
    """Return (rerun, reason) for one completed attempt of a workflow run."""
    if run.get('status') != 'completed' or run.get('conclusion') != 'failure':
        return False, f'run is {run.get("status")}/{run.get("conclusion")}'
    if run.get('run_attempt') != attempt:
        return False, f'attempt {attempt} is not the latest ({run.get("run_attempt")})'
    if attempt >= MAX_ATTEMPT:
        return False, f'automatic rerun limit reached at attempt {attempt}'
    failed = [job for job in jobs if job.get('conclusion') not in PASSED and job.get('name') not in GATES]
    # Compare job ids: a job name alone may repeat within one attempt.
    lost = {job['id'] for job in failed if unacquired(job, annotations)}
    other = [job for job in failed if job['id'] not in lost]
    if other:
        return False, 'failures other than unacquired runners: ' + ', '.join(sorted(job['name'] for job in other))
    if not lost:
        return False, 'no job lost its hosted runner'
    return True, 'hosted runner never came online: ' + ', '.join(sorted(job['name'] for job in failed))


def gh(*args):
    output = subprocess.run(['gh', 'api', '-H', 'Accept: application/vnd.github+json', *args],
                            stdout=subprocess.PIPE, check=True, timeout=60).stdout
    return json.loads(output) if output.strip() else None


def attempt_jobs(repository, run_id, attempt):
    jobs, page = [], 1
    while True:
        batch = gh(f'repos/{repository}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page={page}')['jobs']
        jobs.extend(batch)
        if len(batch) < 100:
            return jobs
        page += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repository', required=True)
    parser.add_argument('--run-id', required=True, type=int)
    parser.add_argument('--attempt', required=True, type=int, help='Attempt that completed')
    parser.add_argument('--dry-run', action='store_true', help='Report the decision without rerunning')
    args = parser.parse_args()
    run = gh(f'repos/{args.repository}/actions/runs/{args.run_id}')
    jobs = attempt_jobs(args.repository, args.run_id, args.attempt)
    rerun, reason = decide(run, args.attempt, jobs,
                           lambda job: gh(f'repos/{args.repository}/check-runs/{job["id"]}/annotations?per_page=100'))
    print(('Rerun' if rerun else 'Skip') + f' run {args.run_id} attempt {args.attempt}: {reason}')
    if rerun and not args.dry_run:
        gh('-X', 'POST', f'repos/{args.repository}/actions/runs/{args.run_id}/rerun-failed-jobs')
        print('Requested a rerun of the failed jobs')


if __name__ == '__main__':
    main()
