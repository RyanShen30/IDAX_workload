#!/usr/bin/env python3
"""Central path, environment, and layout helper for workload_pilot."""
from pathlib import Path
import json
import os
import secrets
import sys
import tomllib

IDAX_REPO = Path('/home/rashen/work/IncrementalDAX')
IDAX_SANDBOX = IDAX_REPO / 'IDAX_sandbox'
ASB_REPO = Path('/home/rashen/work/AgentSandboxBench')
ASB_RAW = ASB_REPO / '.artifacts/agentenv-workload-archive/20261024T153452Z-876603/raw'
PILOT_ROOT = Path('/home/rashen/work/workload_pilot')
RUN_ROOT = Path('/data/workload_pilot_runtime')
AGENT_CACHE_PY = IDAX_REPO / 'idaxfs/benchmarks/support/agent_cache.py'

RUNTIME_DIR = RUN_ROOT / 'runtime'
AENV_HOME = RUNTIME_DIR / 'aenv'
FIRECRACKER_WORK = AENV_HOME / 'firecracker-work'
SOCKETS_DIR = RUNTIME_DIR / 'sockets'
NATIVE_CACHE_DIR = RUNTIME_DIR / 'native-cache'
REGCTL_CONFIG = RUNTIME_DIR / 'regctl.json'
CLI_CONFIG_HOME = RUNTIME_DIR / 'cli'
CLI_CREDS_PATH = CLI_CONFIG_HOME / 'aenv/credentials'

SERVER_BIN = RUN_ROOT / 'build/cargo/release/server'
AENV_BIN = RUN_ROOT / 'build/cargo/release/aenv'
IDAX_NATIVE_BIN = RUN_ROOT / 'build/cargo/release/idax-native'
UBLK_DAEMON_BIN = RUN_ROOT / 'build/cargo/release/uvm-ublk-daemon'
FIRECRACKER_BIN = RUN_ROOT / 'build/firecracker-target/x86_64-unknown-linux-musl/release/firecracker'
KERNEL_VMLINUX = RUN_ROOT / 'build/kernel/vmlinux'
TOOLS_EXT4 = RUN_ROOT / 'build/tools.ext4'
ASSETS_DIR = RUN_ROOT / 'build/assets'
REGCTL_BIN = ASSETS_DIR / 'regctl/v0.11.5/regctl'
BROKER_PY = RUN_ROOT / 'scripts/broker.py'
CONFIGURE_PY = IDAX_SANDBOX / 'scripts/configure.py'

API_ADDR = '127.0.0.1:18080'
API_URL = f'http://{API_ADDR}'
REGISTRY_HOST = 'localhost:15000'


def add_idax_sys_path():
    """Expose IDAX_sandbox scripts/paper_eval/tests via sys.path without copying code."""
    for sub in ('scripts', 'scripts/paper_eval', 'tests'):
        p = str(IDAX_SANDBOX / sub)
        if p not in sys.path:
            sys.path.insert(0, p)


def clean_local_env(extra=None):
    """Return an env dict safe for local server/aenv/regctl HTTP calls (no proxy hijack)."""
    env = dict(os.environ)
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy', 'ALL_PROXY', 'all_proxy'):
        env.pop(key, None)
    env['NO_PROXY'] = 'localhost,127.0.0.1'
    env['no_proxy'] = 'localhost,127.0.0.1'
    env['IDAX_SANDBOX_RUN_ROOT'] = str(RUN_ROOT)
    if extra:
        env.update(extra)
    return env


def ensure_runtime_layout():
    """Verify canonical runtime paths and all required binaries/assets exist."""
    required = {
        'server': SERVER_BIN,
        'aenv': AENV_BIN,
        'idax-native': IDAX_NATIVE_BIN,
        'uvm-ublk-daemon': UBLK_DAEMON_BIN,
        'firecracker': FIRECRACKER_BIN,
        'vmlinux': KERNEL_VMLINUX,
        'tools.ext4': TOOLS_EXT4,
        'assets': ASSETS_DIR,
        'regctl': REGCTL_BIN,
        'broker.py': BROKER_PY,
        'agent_cache.py': AGENT_CACHE_PY,
    }
    missing = [f'{k}={v}' for k, v in required.items() if not v.exists()]
    if missing:
        raise RuntimeError('Missing required IDAX runtime artifacts: ' + ', '.join(missing))

    for d in (RUNTIME_DIR, AENV_HOME, SOCKETS_DIR, NATIVE_CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)
        # Critical for native_gc: runtime subdirs must be canonical (not symlinks).
        if d.resolve() != d:
            raise RuntimeError(f'Runtime directory must be canonical (not symlink): {d} -> {d.resolve()}')

    if not REGCTL_CONFIG.exists():
        REGCTL_CONFIG.write_text(json.dumps({'hosts': {REGISTRY_HOST: {'tls': 'disabled'}}}) + '\n')
    return required


def ensure_cli_credentials():
    """Ensure aenv CLI credentials exist under RUN_ROOT/runtime/cli and return (api_key, cli_env)."""
    if CLI_CREDS_PATH.is_file():
        creds = tomllib.loads(CLI_CREDS_PATH.read_text())
        api_key = creds['api_key']
    else:
        api_key = secrets.token_urlsafe(32)
        CLI_CREDS_PATH.parent.mkdir(parents=True, exist_ok=True)
        CLI_CREDS_PATH.write_text(f'url = {json.dumps(API_URL)}\napi_key = {json.dumps(api_key)}\n')
        CLI_CREDS_PATH.chmod(0o600)
    cli_env = clean_local_env({'XDG_CONFIG_HOME': str(CLI_CONFIG_HOME)})
    return api_key, cli_env


if __name__ == '__main__':
    info = ensure_runtime_layout()
    print(json.dumps({k: str(v) for k, v in info.items()}, indent=2))
