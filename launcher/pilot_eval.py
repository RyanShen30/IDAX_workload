#!/usr/bin/env python3
"""Minimal BPO-4 (OverlayBD vs IDAX) bare-metal evaluation controller for workload_pilot."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pilot_env as pe

pe.add_idax_sys_path()
import observe  # noqa: E402  (direct reuse of IDAX_sandbox/scripts/observe.py)
import control  # noqa: E402  (direct reuse of IDAX_sandbox/scripts/control.py)

PINNED_CPUS = list(range(16, 48, 2))  # 16 physical cores on Socket 0
TARGET_KHZ = 2000000


def save_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n')


def fc_processes():
    pids = set()
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            if os.readlink(p / 'exe').endswith('/firecracker'):
                pids.add(int(p.name))
        except OSError:
            pass
    return pids


def cleanup_wait(before_procs, before_devices):
    deadline = time.monotonic() + 10
    while fc_processes() - before_procs and time.monotonic() < deadline:
        time.sleep(0.1)
    return dict(
        new_processes=sorted(fc_processes() - before_procs),
        new_devices=sorted(str(p) for p in set(Path('/dev').glob('ublkb*')) - before_devices),
    )


def native_server_fds():
    result = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if b'/build/cargo/release/server\x00' not in (proc / 'cmdline').read_bytes():
                continue
            for fd in (proc / 'fd').iterdir():
                try:
                    target = os.readlink(fd)
                    if any(part in target for part in ('/native-cache/', '/idax/', '/idax-restored/', '/native/')):
                        result.append((int(proc.name), fd.name, target))
                except OSError:
                    pass
        except OSError:
            pass
    return sorted(result)


class MemoryIntegral:
    """50 ms cgroup memory.current integral (matching IDAX_sandbox/scripts/paper_eval/common.py)."""

    def __init__(self, cgroup: Path, output: Path):
        self.cgroup = cgroup
        self.output = output
        self.done = threading.Event()
        self.rows = []
        self.thread = None

    def sample(self):
        self.rows.append((time.monotonic_ns(), int((self.cgroup / 'memory.current').read_text())))

    def loop(self):
        while not self.done.wait(0.05):
            self.sample()

    def start(self):
        self.sample()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.done.set()
        if self.thread is not None:
            self.thread.join()
        self.sample()
        with (self.output / 'memory-current.csv').open('w') as stream:
            stream.write('monotonic_ns,memory_current_bytes\n')
            for t, value in self.rows:
                stream.write(f'{t},{value}\n')
        area = sum((b[0] - a[0]) / 1e9 * (a[1] + b[1]) / 2 for a, b in zip(self.rows, self.rows[1:]))
        return dict(
            cgroup_memory_integral_gib_s=area / (2 ** 30),
            memory_integral_duration_s=(self.rows[-1][0] - self.rows[0][0]) / 1e9,
            memory_integral_samples=len(self.rows),
            memory_integral_interval_ms=50,
            memory_integral_scope='start call through final task observation; excludes verify/downloads/cleanup',
        )


def snapshot_artifacts():
    rows = []
    for path in pe.FIRECRACKER_WORK.glob('managed-snapshots/**/capture-timing.json'):
        row = json.loads(path.read_text())
        row['path'] = str(path)
        exports = list(path.parent.glob('**/ram-export.json'))
        if exports:
            ram = json.loads(exports[0].read_text())
            row['ram_export'] = {k: v for k, v in ram.items() if k != 'ranges'}
            commit_file = exports[0].parent / 'overlaybd.commit'
            assert commit_file.is_file(), f'RAM delta artifact missing: {commit_file}'
            row['ram_layer_logical_bytes'] = commit_file.stat().st_size
            row['ram_layer_allocated_bytes'] = commit_file.stat().st_blocks * 512
        rows.append(row)
    return rows


def finish_record(record, cgroup: Path):
    record.setdefault('capture_timings', snapshot_artifacts())
    record['tool_wall_seconds'] = sum(r['wall_ns'] for r in record['actions']) / 1e9
    record['tool_cpu_seconds'] = sum(r['cpu_seconds'] for r in record['actions'])
    record['tool_command_count'] = sum(len(r['actions']) for r in record['actions'])
    record['cgroup_memory_peak_bytes'] = int((cgroup / 'memory.peak').read_text())
    record['cgroup_memory_events'] = {
        line.split()[0]: int(line.split()[1])
        for line in (cgroup / 'memory.events').read_text().splitlines()
        if line.strip()
    }
    for key in ('physical_union_bytes', 'file_cache_union_bytes'):
        record[key] = max(r[key] for r in record['observations'])


def clear_owned_snapshots():
    for name in ('snapshot-store', 'snapshot-local-cache', 'firecracker-work/managed-snapshots'):
        path = pe.AENV_HOME / name
        if path.exists():
            shutil.rmtree(path)


def backing_configs():
    found = []
    for pattern in ('**/image.json', '**/mem_image.json'):
        for path in pe.FIRECRACKER_WORK.glob(pattern):
            try:
                value = json.loads(path.read_text())
                if isinstance(value.get('lowers'), list):
                    found.append(path)
            except (OSError, ValueError):
                pass
    return sorted(set(found))


class HostControl:
    """Lock 16 Socket-0 physical cores (and SMT siblings) to 2.0 GHz and disable KSM; restore in finally."""

    def __init__(self, record_path: Path):
        self.record_path = record_path
        self.saved = {}
        self.prior_ksm = None
        self.ksm_path = Path('/sys/kernel/mm/ksm/run')
        self.record = {}

    def __enter__(self):
        policies = set()
        for cpu in PINNED_CPUS:
            pkg = int(Path(f'/sys/devices/system/cpu/cpu{cpu}/topology/physical_package_id').read_text().strip())
            assert pkg == 0, f'cpu{cpu} belongs to package {pkg}, expected Socket 0'
            siblings = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list').read_text().strip()
            for sibling in siblings.split(','):
                assert '-' not in sibling, f'Unexpected range in thread_siblings_list: {siblings}'
                policies.add(Path(f'/sys/devices/system/cpu/cpufreq/policy{sibling}'))

        self.saved = {
            str(p): {name: (p / name).read_text().strip() for name in ('scaling_min_freq', 'scaling_max_freq', 'scaling_governor')}
            for p in sorted(policies)
        }
        self.prior_ksm = self.ksm_path.read_text()
        self.record = dict(
            cpus=PINNED_CPUS,
            requested_khz=TARGET_KHZ,
            policies=self.saved,
            ksm_before=self.prior_ksm.strip(),
            ksm_during=0,
        )
        save_json(self.record_path, self.record)

        for p in sorted(policies):
            cur_min = int((p / 'scaling_min_freq').read_text().strip())
            if cur_min > TARGET_KHZ:
                (p / 'scaling_min_freq').write_text(str(TARGET_KHZ))
            (p / 'scaling_max_freq').write_text(str(TARGET_KHZ))
            (p / 'scaling_min_freq').write_text(str(TARGET_KHZ))
        self.ksm_path.write_text('0\n')
        self.record['configured'] = {
            str(p): {k: (p / k).read_text().strip() for k in ('scaling_min_freq', 'scaling_max_freq', 'scaling_cur_freq')}
            for p in sorted(policies)
        }
        save_json(self.record_path, self.record)
        return self

    def __exit__(self, exc_type, exc, tb):
        for policy, values in self.saved.items():
            p = Path(policy)
            # Raise max first before raising min (or lower min first before lowering max)
            (p / 'scaling_min_freq').write_text(str(min(TARGET_KHZ, int(values['scaling_min_freq']))))
            (p / 'scaling_max_freq').write_text(values['scaling_max_freq'])
            (p / 'scaling_min_freq').write_text(values['scaling_min_freq'])
        if self.prior_ksm is not None:
            self.ksm_path.write_text(self.prior_ksm)
        deadline = time.monotonic() + 2.0
        while True:
            ok = all(
                (Path(p) / key).read_text().strip() == val
                for p, values in self.saved.items()
                for key, val in values.items()
            ) and self.ksm_path.read_text().strip() == self.prior_ksm.strip()
            self.record['restored'] = ok
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        save_json(self.record_path, self.record)


class PilotRunner:
    def __init__(self, task_dir: Path, task_cfg: dict, api_key: str, cli_env: dict):
        self.task_dir = task_dir
        self.task = task_cfg
        self.api_key = api_key
        self.cli_env = cli_env
        assert int(self.task['memory_mib']) <= 3072, f"memory_mib must be <= 3072 (got {self.task['memory_mib']})"

    def http(self, path, body=None, method=None, timeout=300):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            pe.API_URL + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={'X-API-Key': self.api_key, 'Content-Type': 'application/json'},
            method=method,
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                data = resp.read()
                return json.loads(data) if data else None
        except urllib.error.HTTPError as err:
            raise RuntimeError(f'HTTP {err.code} on {path}: {err.read().decode(errors="replace")}') from None

    def cli(self, *args, timeout=1800):
        proc = subprocess.run(
            [str(pe.AENV_BIN), *args],
            env=self.cli_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode:
            raise RuntimeError(f'aenv {args} failed (rc={proc.returncode}): {proc.stderr.strip()} {proc.stdout.strip()}')
        return proc.stdout.strip()

    def locate(self, sid: str):
        for pid in fc_processes():
            try:
                if '/' + sid + '/' in os.readlink(f'/proc/{pid}/fd/1'):
                    directory = Path(f'/proc/{pid}/cwd').resolve()
                    if (directory / 'firecracker.socket').is_socket():
                        return dict(sid=sid, pid=pid, work=directory)
            except OSError:
                pass
        raise RuntimeError(f'Firecracker process not found for {sid}')

    def start_vm(self):
        sid = self.cli(
            'start', '--cold', '-d', '--timeout', '7200',
            '--cpu', str(self.task['cpus']),
            '--memory', str(self.task['memory_mib']),
            self.task['image'],
        )
        inst = self.locate(sid)
        # Detect python3 inside guest once per cold-started VM (children inherit it)
        py = self.cli('exec', sid, '--', 'sh', '-c',
                      'command -v python3 || command -v /usr/bin/python3 || command -v /usr/local/bin/python3')
        inst['python3'] = py.splitlines()[-1].strip()
        return inst

    def start_service(self, mode: str, output: Path, cgroup: Path):
        subprocess.run(
            [sys.executable, str(pe.CONFIGURE_PY), '--mode', mode],
            check=True,
            env=pe.clean_local_env({'IDAX_IMAGE_GC': 'off'}),
            stdout=subprocess.DEVNULL,
        )
        server_env = pe.clean_local_env({
            'API_ADDR': pe.API_ADDR,
            'AENV_API_KEY': self.api_key,
            'REGCTL_CONFIG': str(pe.REGCTL_CONFIG),
            'IDAX_VSOCK_RECONNECT': 'fast',
            'IDAX_RESTORE_PREFAULT_BYTES': '131072',
            'IDAX_IMAGE_GC': 'off',
            'IDAX_RAM_ZEROED': 'on',
            'IDAX_CAPTURE_HANDOFF': 'on',
            'IDAX_FORK_TIMELINE': str(output / 'fork-timeline.jsonl'),
        })
        log = (output / 'server.log').open('wb')

        def enter():
            os.sched_setaffinity(0, set(PINNED_CPUS))
            (cgroup / 'cgroup.procs').write_text(str(os.getpid()))

        server = subprocess.Popen(
            [str(pe.SERVER_BIN), '--config', str(pe.RUNTIME_DIR / f'{mode}.toml')],
            env=server_env,
            stdout=log,
            stderr=subprocess.STDOUT,
            preexec_fn=enter,
        )
        deadline = time.monotonic() + 60
        while True:
            if server.poll() is not None:
                raise RuntimeError(f'server failed to start; see {output / "server.log"}')
            try:
                self.http('/sandboxes', timeout=5)
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        return server, log

    def stop_service(self, server, log, cgroup: Path):
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        log.close()
        deadline = time.monotonic() + 10
        while (cgroup / 'cgroup.procs').read_text().strip() and time.monotonic() < deadline:
            time.sleep(0.1)
        remaining = (cgroup / 'cgroup.procs').read_text().strip()
        assert not remaining, f'service left cgroup processes: {remaining}'

    def build_replay_bundle(self, bundle_path: Path):
        with tarfile.open(bundle_path, 'w') as archive:
            archive.add(self.task_dir / 'segments', arcname='idax-trace/segments')
            archive.add(pe.PILOT_ROOT / 'launcher/pilot_replay.py', arcname='pilot_replay.py')
            archive.add(pe.AGENT_CACHE_PY, arcname='agent_cache.py')
            archive.add(self.task_dir / 'verify.sh', arcname='verify.sh')

    def install_payloads(self, instance: dict, bundle_path: Path):
        self.cli('upload', instance['sid'], str(bundle_path), '/run/replay.tar')
        self.cli('exec', instance['sid'], '--', 'bash', '-c',
                 'mkdir -p /probe/input /probe/work && tar -C /run -xf /run/replay.tar && rm -f /run/replay.tar && chmod +x /run/verify.sh')
        input_tar = self.task_dir / 'input-bundle.tar'
        if input_tar.exists():
            self.cli('upload', instance['sid'], str(input_tar.resolve()), '/run/input-bundle.tar')
            self.cli('exec', instance['sid'], '--', 'bash', '-c',
                     'tar -C /probe -xf /run/input-bundle.tar && rm -f /run/input-bundle.tar')

    def run_segment(self, instance: dict, segment_name: str, branch: str, extra_env=None):
        env_args = ['env', 'IDAX_REPLAY_DRAIN_HEAD=1']
        for k, v in (extra_env or {}).items():
            env_args.append(f'{k}={v}')
        timeout_s = int(self.task.get('step_timeout_s', 300))
        out = self.cli(
            'exec', instance['sid'], '--',
            *env_args,
            instance['python3'], '/run/pilot_replay.py',
            segment_name, branch,
            '--workdir', self.task['workdir'],
            '--timeout', str(timeout_s),
        )
        result = json.loads(out.splitlines()[-1])
        print(json.dumps(dict(
            task=self.task['task_id'],
            branch=branch,
            segment=segment_name,
            steps=len(result['actions']),
            wall_s=round(result['wall_ns'] / 1e9, 3),
        )), flush=True)
        return result

    def observe_stage(self, active, cgroup: Path, output: Path, label: str):
        for row in active:
            out = self.cli(
                'exec', row['sid'], '--', row['python3'], '-c',
                'import sys,json;sys.path.insert(0,"/run");from agent_cache import census;print(json.dumps(census()))',
            )
            row['cache'] = json.loads(out.splitlines()[-1])
        sample = observe.measure(active, cgroup, backing_configs())
        sample['stage'] = label
        sample['monotonic_ns'] = time.monotonic_ns()
        sample['sandbox_count'] = len(active)
        save_json(output / f'{label}-memory.json', sample)
        return sample

    def verify_and_collect(self, instance: dict, output: Path, branch: str):
        dest = output / branch
        dest.mkdir(parents=True, exist_ok=True)
        self.cli('exec', instance['sid'], '--', 'bash', '/run/verify.sh', '/run/idax-verify.json')
        self.cli('exec', instance['sid'], '--', 'bash', '-c',
                 f'tar -C /run/idax-results -cf /run/results.tar {branch}')
        self.cli('download', instance['sid'], '/run/idax-verify.json', str(dest / 'verify.json'))
        self.cli('download', instance['sid'], '/run/results.tar', str(dest / 'results.tar'))
        return json.loads((dest / 'verify.json').read_text())

    def probe_file_cow_sharing(self, active, mode: str, file_path: str, samples: int = 2048):
        """Post-measurement page-level CoW & 4-way Host PFN sharing probe across a single DB file."""
        guest_py = (
            'import ctypes as C, hashlib, json, os, struct, sys\n'
            'path, n = sys.argv[1], int(sys.argv[2])\n'
            'st = os.stat(path)\n'
            'pages = st.st_size // 4096\n'
            'length = pages * 4096\n'
            'step = max(1, pages // n)\n'
            'offsets = [i * 4096 for i in range(0, pages, step)][:n]\n'
            'libc = C.CDLL(None, use_errno=True)\n'
            'libc.mmap.argtypes = [C.c_void_p, C.c_size_t, C.c_int, C.c_int, C.c_int, C.c_long]\n'
            'libc.mmap.restype = C.c_void_p\n'
            'libc.munmap.argtypes = [C.c_void_p, C.c_size_t]\n'
            'libc.munmap.restype = C.c_int\n'
            'fd = os.open(path, os.O_RDONLY)\n'
            'base_va = libc.mmap(None, length, 1, 1, fd, 0)\n'
            'if base_va in (None, 0, (1 << 64) - 1):\n'
            '    raise OSError(C.get_errno(), "mmap failed")\n'
            'out = []\n'
            'try:\n'
            '    with open("/proc/self/pagemap", "rb", buffering=0) as pm:\n'
            '        for off in offsets:\n'
            '            va = base_va + off\n'
            '            chunk = C.string_at(va, 4096)\n'
            '            entry, = struct.unpack("Q", os.pread(pm.fileno(), 8, (va // 4096) * 8))\n'
            '            gpa = ((entry & ((1 << 55) - 1)) * 4096) if (entry >> 63) else None\n'
            '            h = hashlib.blake2b(chunk, digest_size=8).hexdigest()\n'
            '            out.append([off, gpa, h])\n'
            'finally:\n'
            '    libc.munmap(base_va, length)\n'
            '    os.close(fd)\n'
            'print(json.dumps({"size": st.st_size, "total_4k_pages": pages, "samples": out}))\n'
        )
        per_vm = []
        for idx, inst in enumerate(active):
            raw = self.cli('exec', inst['sid'], '--', inst['python3'], '-c', guest_py, file_path, str(samples))
            gdata = json.loads(raw.splitlines()[-1])
            regions = observe.api(inst['work'], 'GET', '/vm/guest-memory-regions')
            ram_base = regions[0]['base_host_virt_addr']
            ram_size = regions[0]['size']
            idax_state = None
            if mode == 'idax' and (inst['work'] / 'idax.sock').exists():
                idax_state = control.command(inst['work'] / 'idax.sock', {'op': 'query'})
            aperture = idax_state['state']['aperture'] if idax_state else None
            cap = idax_state['state']['capacity'] if idax_state else 0
            idax_hva = idax_state['hva'] if idax_state else None

            vm_rows = []
            with open(f"/proc/{inst['pid']}/pagemap", 'rb', buffering=0) as hpm:
                for off, gpa, digest in gdata['samples']:
                    if gpa is None:
                        vm_rows.append((off, None, 'absent', digest))
                        continue
                    if gpa < ram_size:
                        hva = ram_base + gpa
                        loc = 'guest_ram'
                    elif aperture is not None and aperture <= gpa < aperture + cap:
                        hva = idax_hva + (gpa - aperture)
                        loc = 'idax_aperture'
                    else:
                        vm_rows.append((off, None, 'other', digest))
                        continue
                    entry, = struct.unpack('Q', os.pread(hpm.fileno(), 8, (hva // 4096) * 8))
                    pfn = (entry & ((1 << 55) - 1)) if (entry >> 63) else None
                    vm_rows.append((off, pfn, loc, digest))
            per_vm.append(dict(branch=f'branch_{idx}', size=gdata['size'], total_4k_pages=gdata['total_4k_pages'], rows=vm_rows))

        n_samples = min(len(v['rows']) for v in per_vm)
        unmodified = 0
        unmodified_4way_shared = 0
        unmodified_all_aperture = 0
        modified = 0
        modified_isolated = 0
        modified_in_ram = 0
        union_pfns = set()
        total_present_refs = 0

        for i in range(n_samples):
            digests = [v['rows'][i][3] for v in per_vm]
            pfns = [v['rows'][i][1] for v in per_vm]
            locs = [v['rows'][i][2] for v in per_vm]
            for p in pfns:
                if p:
                    union_pfns.add(p)
                    total_present_refs += 1
            if len(set(digests)) == 1:
                unmodified += 1
                if all(pfns) and len(set(pfns)) == 1:
                    unmodified_4way_shared += 1
                if all(l == 'idax_aperture' for l in locs):
                    unmodified_all_aperture += 1
            else:
                modified += 1
                # Verify write isolation: any two VMs with different content must NOT share the same Host PFN
                pfn_to_digest = {}
                isolated = True
                for d, p in zip(digests, pfns):
                    if p is None:
                        continue
                    if p in pfn_to_digest and pfn_to_digest[p] != d:
                        isolated = False
                    pfn_to_digest[p] = d
                if isolated:
                    modified_isolated += 1
                # Check how many diverging pages sit in private guest_ram
                if any(l == 'guest_ram' for l in locs):
                    modified_in_ram += 1

        return dict(
            file_path=file_path,
            file_size_bytes=per_vm[0]['size'],
            total_4k_pages=per_vm[0]['total_4k_pages'],
            sampled_offsets=n_samples,
            unmodified_offsets=unmodified,
            unmodified_4way_shared_pfn=unmodified_4way_shared,
            unmodified_4way_shared_pct=round(unmodified_4way_shared / unmodified * 100.0, 2) if unmodified else 0.0,
            unmodified_all_idax_aperture=unmodified_all_aperture,
            modified_offsets=modified,
            modified_write_isolated=modified_isolated,
            modified_with_private_ram=modified_in_ram,
            unique_host_pfns=len(union_pfns),
            total_present_vm_page_refs=total_present_refs,
            dedup_ratio=round(total_present_refs / len(union_pfns), 3) if union_pfns else 0.0,
        )

    def warm(self, mode: str, output: Path):
        safe = re.sub(r'[^a-zA-Z0-9_-]+', '_', self.task['task_id'])
        cgroup = Path('/sys/fs/cgroup') / f'idax-pilot-warm-{safe}-{mode}'
        if cgroup.exists():
            cgroup.rmdir()
        cgroup.mkdir()
        server, log = self.start_service(mode, output, cgroup)
        sid = None
        try:
            inst = self.start_vm()
            sid = inst['sid']
            self.cli('delete', sid)
            sid = None
        finally:
            if sid:
                try:
                    self.cli('delete', sid)
                except Exception:
                    pass
            self.stop_service(server, log, cgroup)
            cgroup.rmdir()

    def run_once(self, mode: str, round_number: int, output: Path, bundle_path: Path):
        safe = re.sub(r'[^a-zA-Z0-9_-]+', '_', self.task['task_id'])
        cgroup = Path('/sys/fs/cgroup') / f'idax-pilot-{safe}-{mode}-r{round_number}'
        if cgroup.exists():
            cgroup.rmdir()
        cgroup.mkdir()

        server, log = self.start_service(mode, output, cgroup)
        before_procs = fc_processes()
        before_devs = set(Path('/dev').glob('ublkb*'))
        before_fds = native_server_fds()
        owned = []
        record = dict(
            task_id=self.task['task_id'],
            mode=mode,
            round=round_number,
            cpus=self.task['cpus'],
            memory_mib=self.task['memory_mib'],
            concurrent_sandboxes=4,
            vsock_reconnect='fast',
            restore_prefault_budget_bytes=131072,
            actions=[],
            observations=[],
            fork_ns=[],
            fork_intervals=[],
            verify={},
            passed=False,
        )
        monitor = MemoryIntegral(cgroup, output)
        monitoring = False
        try:
            monitor.start()
            monitoring = True

            t0 = time.monotonic_ns()
            parent = self.start_vm()
            owned.append(parent)
            record['start_ns'] = time.monotonic_ns() - t0

            self.install_payloads(parent, bundle_path)

            prefix_env = dict(self.task.get('env', {}), **self.task.get('prefix_env', {}))
            suffix_env = dict(self.task.get('env', {}), **self.task.get('suffix_env', {}))

            record['actions'].append(self.run_segment(parent, 'prefix', 'branch_0', prefix_env))
            record['observations'].append(self.observe_stage([parent], cgroup, output, 'prefix'))

            captures_before = {r['path'] for r in snapshot_artifacts()}
            t_fork = time.monotonic_ns()
            resp = self.http(f'/sandboxes/{parent["sid"]}/fork', {'count': 3})
            t_fork_end = time.monotonic_ns()
            children = []
            for entry in resp:
                if entry.get('sandbox'):
                    child = self.locate(entry['sandbox']['sandboxID'])
                    child['python3'] = parent['python3']
                    children.append(child)
            owned.extend(children)
            assert len(children) == 3, f'Expected 3 forked children, got: {resp}'
            record['fork_ns'].append(t_fork_end - t_fork)
            new_caps = [r for r in snapshot_artifacts() if r['path'] not in captures_before]
            assert len(new_caps) == 1, f'Expected 1 capture timing, got {len(new_caps)}'
            new_caps[0]['operation'] = 's1-fork'
            record['capture_timings'] = new_caps
            record['fork_intervals'].append(dict(
                generation='s1',
                start_ns=t_fork,
                end_ns=t_fork_end,
                parent_work=str(parent['work']),
                children=[str(c['work']) for c in children],
            ))

            active = [parent, *children]
            record['observations'].append(self.observe_stage(active, cgroup, output, 'fork-ready'))

            def run_branch(idx: int):
                return self.run_segment(active[idx], f'suffix_{idx}', f'branch_{idx}', suffix_env)

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                for res in pool.map(run_branch, range(4)):
                    record['actions'].append(res)

            record['observations'].append(self.observe_stage(active, cgroup, output, 'tasks-complete'))
            record.update(monitor.stop())
            monitoring = False

            # Verification & artifact download strictly AFTER all memory observations finish
            for idx, inst in enumerate(active):
                branch = f'branch_{idx}'
                record['verify'][branch] = self.verify_and_collect(inst, output, branch)

            if self.task.get('cow_probe_file'):
                record['cow_probe'] = self.probe_file_cow_sharing(
                    active, mode, self.task['cow_probe_file'],
                    samples=int(self.task.get('cow_probe_samples', 2048)),
                )
                save_json(output / 'cow-probe.json', record['cow_probe'])

            finish_record(record, cgroup)
            record['passed'] = True
        except Exception as err:
            record['error'] = repr(err)
            raise
        finally:
            if monitoring:
                record.update(monitor.stop())
            for inst in list(owned):
                try:
                    self.cli('delete', inst['sid'])
                except Exception as err:
                    record.setdefault('cleanup_errors', []).append(str(err))
            record['cleanup'] = cleanup_wait(before_procs, before_devs)
            record['cleanup']['new_native_server_fds'] = [r for r in native_server_fds() if r not in before_fds]
            if any(record['cleanup'].values()) or record.get('cleanup_errors'):
                record['passed'] = False
            self.stop_service(server, log, cgroup)
            cgroup.rmdir()
            record['cgroup_removed'] = not cgroup.exists()
            save_json(output / 'result.json', record)
        return record


def check_equivalence(runs: list):
    """Compare step exit-code vectors and verify.json deterministic fields across all runs."""
    def exit_vector(run):
        return {(a['branch'], a['segment']): [s['exit_code'] for s in a['actions']] for a in run['actions']}

    def norm_verify(run):
        out = {}
        for branch, data in sorted(run['verify'].items()):
            out[branch] = {k: v for k, v in data.items() if not k.endswith('_elapsed_s')}
        return out

    ref_codes = exit_vector(runs[0])
    ref_verify = norm_verify(runs[0])
    for r in runs[1:]:
        got_codes = exit_vector(r)
        if got_codes != ref_codes:
            raise AssertionError(f'Exit code vector mismatch between {runs[0]["mode"]}-r{runs[0]["round"]} and {r["mode"]}-r{r["round"]}: {ref_codes} vs {got_codes}')
        got_verify = norm_verify(r)
        if got_verify != ref_verify:
            raise AssertionError(f'Verify mismatch between {runs[0]["mode"]}-r{runs[0]["round"]} and {r["mode"]}-r{r["round"]}: {ref_verify} vs {got_verify}')
    return dict(
        tool_exit_codes_equal=True,
        verify_equal=True,
        branches=sorted(ref_verify.keys()),
        reference_verify=ref_verify,
    )


def summarize_run(r: dict):
    o_direct_ok = all(
        all(fd['direct'] for fd in obs['body_io_fds']) and len(obs['body_io_fds']) > 0
        for obs in r['observations']
    )
    stages = {obs['stage']: obs for obs in r['observations']}
    return dict(
        mode=r['mode'],
        round=r['round'],
        passed=r['passed'],
        start_ms=round(r['start_ns'] / 1e6, 2),
        fork_ms=round(r['fork_ns'][0] / 1e6, 2) if r['fork_ns'] else None,
        tool_wall_s=round(r['tool_wall_seconds'], 2),
        tool_cpu_s=round(r['tool_cpu_seconds'], 2),
        host_pfn_union_mib=round(r['physical_union_bytes'] / (1 << 20), 2),
        file_cache_pfn_union_mib=round(r['file_cache_union_bytes'] / (1 << 20), 2),
        cgroup_peak_mib=round(r['cgroup_memory_peak_bytes'] / (1 << 20), 2),
        cgroup_integral_gib_s=round(r.get('cgroup_memory_integral_gib_s', 0.0), 3),
        stages_mib={
            name: {
                'host_pfn': round(obs['physical_union_bytes'] / (1 << 20), 2),
                'file_cache_pfn': round(obs['file_cache_union_bytes'] / (1 << 20), 2),
                'guest_reg_cache': round(obs['regular_guest_cache_bytes'] / (1 << 20), 2),
                'source_body_cache': round(obs['source_body_cache_bytes'] / (1 << 20), 2),
                'cgroup_cur': round(obs['cgroup_memory_current_bytes'] / (1 << 20), 2),
            }
            for name, obs in stages.items()
        },
        o_direct_ok=o_direct_ok,
        cleanup_zero_residue=not any(r['cleanup'].values()) and not r.get('cleanup_errors'),
        cow_probe=r.get('cow_probe'),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True, help='Task ID under workload_pilot/tasks/')
    parser.add_argument('--rounds', type=int, default=1)
    parser.add_argument('--skip-warm', action='store_true')
    parser.add_argument('--output-dir', type=Path, default=None)
    args = parser.parse_args()

    assert os.geteuid() == 0, 'pilot_eval.py must be run with sudo'
    pe.ensure_runtime_layout()
    api_key, cli_env = pe.ensure_cli_credentials()

    task_dir = pe.PILOT_ROOT / 'tasks' / args.task
    task_cfg = json.loads((task_dir / 'task.json').read_text())

    ts = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    run_root = args.output_dir or (pe.PILOT_ROOT / 'results/runs' / f'{args.task}-{ts}')
    run_root.mkdir(parents=True, exist_ok=True)

    # Ensure root cgroup delegates memory, cpu, pids
    Path('/sys/fs/cgroup/cgroup.subtree_control').write_text('+memory +cpu +pids')

    runner = PilotRunner(task_dir, task_cfg, api_key, cli_env)
    bundle_path = pe.RUN_ROOT / 'scratch' / f'replay-{args.task}-{os.getpid()}.tar'
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    runner.build_replay_bundle(bundle_path)

    def handle_term(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, handle_term)
    signal.signal(signal.SIGINT, handle_term)

    report = dict(
        task_id=args.task,
        task_config=task_cfg,
        run_dir=str(run_root),
        rounds=args.rounds,
        concurrent_sandboxes=4,
        passed=False,
        runs=[],
        summaries=[],
    )
    try:
        with HostControl(run_root / 'benchmark-host.json'):
            if not args.skip_warm:
                for mode in ('overlaybd', 'idax'):
                    warm_dir = run_root / f'warm-{mode}'
                    warm_dir.mkdir(exist_ok=True)
                    print(f'PILOT_WARM {args.task} {mode}', flush=True)
                    runner.warm(mode, warm_dir)

            for r in range(1, args.rounds + 1):
                modes = ('overlaybd', 'idax') if r % 2 == 1 else ('idax', 'overlaybd')
                for mode in modes:
                    clear_owned_snapshots()
                    os.sync()
                    Path('/proc/sys/vm/drop_caches').write_text('3')
                    out = run_root / f'r{r}-{mode}'
                    out.mkdir(exist_ok=True)
                    print(f'PILOT_START {args.task} round={r} mode={mode}', flush=True)
                    row = runner.run_once(mode, r, out, bundle_path)
                    row['raw_directory'] = str(out.relative_to(run_root))
                    report['runs'].append(row)
                    report['summaries'].append(summarize_run(row))
                    save_json(run_root / 'result.json', report)
                    print(f'PILOT_DONE {args.task} round={r} mode={mode} passed={row["passed"]}', flush=True)

        report['equivalence'] = check_equivalence(report['runs'])
        report['passed'] = all(r['passed'] for r in report['runs'])
    except Exception as err:
        report['error'] = repr(err)
        raise
    finally:
        bundle_path.unlink(missing_ok=True)
        save_json(run_root / 'result.json', report)
        print(json.dumps({
            'task_id': report['task_id'],
            'run_dir': report['run_dir'],
            'passed': report['passed'],
            'summaries': report['summaries'],
            'equivalence': report.get('equivalence'),
            'error': report.get('error'),
        }, indent=2), flush=True)


if __name__ == '__main__':
    main()
