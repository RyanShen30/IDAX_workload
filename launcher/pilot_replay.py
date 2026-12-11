#!/usr/bin/env python3
"""General (non-SWE) guest command replayer modeled on IDAX_sandbox/src/measure/agent_replay.py.

Preserves IDAX_REPLAY_DRAIN_HEAD=1 (head() draining stdin pipes while keeping pipefail),
per-step stdout/stderr, wall_ns, and RUSAGE_CHILDREN CPU timing, without hardcoding
/testbed or git diff.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import resource
import subprocess
import time

csv.field_size_limit(16 * 1024 * 1024)

PIPE_ENV = '''# Stabilize bounded pipeline readers without suppressing pipefail.
head() {
  if [[ -p /dev/stdin ]]; then
    command head "$@"
    local idax_head_status=$?
    command cat >/dev/null
    return "$idax_head_status"
  else
    command head "$@"
  fi
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('segment')
    parser.add_argument('branch')
    parser.add_argument('--workdir', required=True)
    parser.add_argument('--timeout', type=int, default=300)
    parser.add_argument('--trace-root', type=Path, default=Path('/run/idax-trace'))
    parser.add_argument('--results-root', type=Path, default=Path('/run/idax-results'))
    args = parser.parse_args()

    output = args.results_root / args.branch / args.segment
    output.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update(BRANCH=args.branch, ROUND=args.segment, IDAX_PILOT_ROOT=str(args.trace_root))
    drain_head = env.get('IDAX_REPLAY_DRAIN_HEAD') == '1'
    if drain_head:
        pipe_env = Path('/run/idax-pipe-env')
        pipe_env.write_text(PIPE_ENV)
        env['BASH_ENV'] = str(pipe_env)

    records = []
    tsv_path = args.trace_root / 'segments' / args.segment / 'actions.tsv'
    with tsv_path.open(newline='') as stream:
        for action in csv.DictReader(stream, delimiter='\t'):
            step = action['step']
            step_timeout = int(action['timeout']) if action.get('timeout') else args.timeout
            step_cwd = action.get('cwd') or args.workdir
            started = time.monotonic_ns()
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
            with (output / f'{step}.stdout').open('wb') as stdout, \
                 (output / f'{step}.stderr').open('wb') as stderr:
                try:
                    result = subprocess.run(
                        ['bash', '-o', 'pipefail', '-c', action['command']],
                        cwd=step_cwd,
                        env=env,
                        stdout=stdout,
                        stderr=stderr,
                        timeout=step_timeout,
                    )
                    code = result.returncode
                except subprocess.TimeoutExpired:
                    code = 124
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            records.append(dict(
                step=step,
                exit_code=code,
                wall_ns=time.monotonic_ns() - started,
                cpu_seconds=(after.ru_utime + after.ru_stime) - (before.ru_utime + before.ru_stime),
            ))

    value = dict(
        segment=args.segment,
        branch=args.branch,
        workdir=args.workdir,
        actions=records,
        wall_ns=sum(r['wall_ns'] for r in records),
        cpu_seconds=sum(r['cpu_seconds'] for r in records),
        drain_head_pipelines=drain_head,
    )
    (output / 'result.json').write_text(json.dumps(value, indent=2) + '\n')
    print(json.dumps(value), flush=True)


if __name__ == '__main__':
    main()
