#!/usr/bin/env python3
"""Tests for infra/monitoring (Grafana Alloy -> Grafana Cloud Free).

Covers:
  - config.alloy collector set, Docker/veth/overlay/partition exclusions,
    metric allowlist, active series budget across the fleet, and real
    `alloy validate` when ALLOY_BIN or `alloy` is available;
  - check-env.sh validation and permission enforcement without leaking tokens;
  - install.sh idempotency, credential handling, validation gate, and
    --remove-datadog safety checks against stubbed system commands;
  - rollout.sh fleet discovery, stdin credential streaming, resume commands,
    and Bash 3.2 compatibility.
"""
from pathlib import Path
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONFIG = HERE / 'config.alloy'
CHECK_ENV = HERE / 'check-env.sh'
INSTALL = HERE / 'install.sh'
ROLLOUT = HERE / 'rollout.sh'
FLEET_SLOTS = ROOT / 'infra/runners/fleet_slots.py'

REQUIRE_BASH3 = os.environ.get('REQUIRE_BASH3') == '1'
REQUIRE_ALLOY = os.environ.get('REQUIRE_ALLOY') == '1'


def find_bash3():
    candidates = []
    if os.environ.get('BASH3_BIN'):
        candidates.append(os.environ['BASH3_BIN'])
    for candidate in (
        os.path.join(os.environ.get('BASH3_CACHE_DIR', ''), 'bash'),
        os.path.expanduser('~/.cache/intent/bash3/bash'),
        '/bin/bash',
    ):
        if candidate:
            candidates.append(candidate)
    for path in candidates:
        if not path or not os.path.isfile(path) or not os.access(path, os.X_OK):
            continue
        res = subprocess.run([path, '-c', 'printf %s "$BASH_VERSION"'],
                             capture_output=True, text=True)
        if res.returncode == 0 and res.stdout.startswith('3.2.'):
            return path
    return None


BASH3 = find_bash3()


def write_exe(path: Path, body: str):
    path.write_text(body)
    path.chmod(0o755)


def extract_attr(text: str, block_prefix: str, attr: str) -> str:
    idx = text.index(block_prefix)
    rest = text[idx:]
    match = re.search(rf'{re.escape(attr)}\s*=\s*"([^"]+)"', rest)
    if not match:
        raise AssertionError(f'{attr} not found in {block_prefix}')
    return match.group(1)


class ConfigContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = CONFIG.read_text()

    def test_collectors_match_trimmed_set(self):
        match = re.search(r'set_collectors\s*=\s*\[(.*?)\]', self.text, re.S)
        self.assertIsNotNone(match, 'set_collectors block missing')
        collectors = re.findall(r'"([^"]+)"', match.group(1))
        expected = [
            'cpu', 'diskstats', 'filefd', 'filesystem', 'loadavg',
            'meminfo', 'netdev', 'stat', 'time', 'uname',
        ]
        self.assertEqual(collectors, expected)
        for noisy in ('systemd', 'processes', 'hwmon', 'netstat', 'vmstat', 'softnet', 'thermal_zone'):
            self.assertNotIn(noisy, collectors)

    def test_filesystem_filters_drop_docker_and_virtual_mounts(self):
        fs_exclude = re.compile(extract_attr(self.text, 'filesystem {', 'fs_types_exclude'))
        mp_exclude = re.compile(extract_attr(self.text, 'filesystem {', 'mount_points_exclude'))

        for fstype in ('overlay', 'tmpfs', 'proc', 'sysfs', 'cgroup2', 'squashfs', 'efivarfs'):
            self.assertIsNotNone(fs_exclude.search(fstype), f'{fstype} should be excluded')
        for fstype in ('ext4', 'xfs', 'btrfs', 'vfat'):
            self.assertIsNone(fs_exclude.search(fstype), f'{fstype} should be kept')

        for mount in ('/var/lib/docker/overlay2/abc/merged', '/run/user/1000', '/sys/fs/cgroup', '/proc', '/dev', '/snap/core22/1'):
            self.assertIsNotNone(mp_exclude.search(mount), f'{mount} should be excluded')
        for mount in ('/', '/boot', '/boot/efi', '/srv/sccache'):
            self.assertIsNone(mp_exclude.search(mount), f'{mount} should be kept')

    def test_netdev_filters_drop_ephemeral_container_interfaces(self):
        exclude = re.compile(extract_attr(self.text, 'netdev {', 'device_exclude'))
        for iface in ('lo', 'veth1a2b3c4', 'docker0', 'br-0123456789ab', 'gh-runners0', 'virbr0', 'cali123'):
            self.assertIsNotNone(exclude.search(iface), f'{iface} should be excluded')
        for iface in ('eth0', 'enp2s0f0np0', 'enp7s0', 'tailscale0'):
            self.assertIsNone(exclude.search(iface), f'{iface} should be kept')

    def test_disk_filters_keep_whole_disks_only(self):
        exclude = re.compile(extract_attr(self.text, 'disk {', 'device_exclude'))
        for dev in ('loop0', 'ram0', 'fd0', 'sr0', 'zram0', 'dm-0', 'nvme0n1p1', 'nvme1n1p2', 'sda1', 'vda2'):
            self.assertIsNotNone(exclude.search(dev), f'{dev} should be excluded')
        for dev in ('nvme0n1', 'nvme1n1', 'sda', 'vda'):
            self.assertIsNone(exclude.search(dev), f'{dev} should be kept')

    def test_metric_allowlist_keeps_dashboard_metrics_and_drops_noise(self):
        allow = re.compile(extract_attr(self.text, 'prometheus.relabel "trim_host"', 'regex'))
        must_keep = [
            'up',
            'node_cpu_seconds_total',
            'node_load1', 'node_load5', 'node_load15',
            'node_memory_MemTotal_bytes', 'node_memory_MemAvailable_bytes',
            'node_memory_SwapTotal_bytes', 'node_memory_SwapFree_bytes',
            'node_filesystem_size_bytes', 'node_filesystem_avail_bytes',
            'node_filesystem_files', 'node_filesystem_files_free',
            'node_disk_read_bytes_total', 'node_disk_written_bytes_total',
            'node_disk_io_time_seconds_total',
            'node_network_receive_bytes_total', 'node_network_transmit_bytes_total',
            'node_network_receive_drop_total', 'node_network_transmit_errs_total',
            'node_filefd_allocated', 'node_filefd_maximum',
            'node_boot_time_seconds', 'node_time_seconds', 'node_uname_info',
        ]
        for metric in must_keep:
            self.assertIsNotNone(allow.fullmatch(metric), f'{metric} must match allowlist')

        must_drop = [
            'node_cpu_guest_seconds_total',
            'node_memory_Slab_bytes',
            'node_memory_HugePages_Total',
            'node_network_info',
            'node_network_up',
            'node_disk_info',
            'node_scrape_collector_duration_seconds',
            'go_goroutines',
        ]
        for metric in must_drop:
            self.assertIsNone(allow.fullmatch(metric), f'{metric} must be dropped')

    def test_fleet_active_series_stays_under_half_of_free_cap(self):
        # 6 hosts @ 32 threads (intent1 + intent-ci1..5) + 1 host @ 24 threads (intent-cache)
        # Upper-bound assumptions: 8 CPU modes, 3 load, 8 memory, 3 mounts * 6,
        # 2 NVMe disks * 5, 5 NICs * 6, 2 filefd, 4 uptime/meta.
        def host_series(threads: int, mounts: int = 3, disks: int = 2, nics: int = 5) -> int:
            return (threads * 8) + 3 + 8 + (mounts * 6) + (disks * 5) + (nics * 6) + 2 + 4

        fleet_total = 6 * host_series(32) + host_series(24)
        self.assertLess(fleet_total, 5000, f'fleet total {fleet_total} leaves too little headroom under 10,000 cap')

    def test_credentials_come_only_from_env_and_scrape_is_60s(self):
        self.assertIn('scrape_interval = "60s"', self.text)
        self.assertIn('sys.env("GRAFANA_CLOUD_PROM_URL")', self.text)
        self.assertIn('sys.env("GRAFANA_CLOUD_PROM_USER")', self.text)
        self.assertIn('sys.env("GRAFANA_CLOUD_API_KEY")', self.text)
        self.assertIn('replacement  = "integrations/node_exporter"', self.text)
        self.assertIn('replacement  = constants.hostname', self.text)

    def test_real_alloy_validate_when_binary_available(self):
        alloy = os.environ.get('ALLOY_BIN') or shutil.which('alloy')
        if not alloy:
            if REQUIRE_ALLOY:
                self.fail('alloy binary not found and REQUIRE_ALLOY=1')
            self.skipTest('set ALLOY_BIN to run real `alloy validate`')
        res = subprocess.run([alloy, 'validate', str(CONFIG)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class CheckEnvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_env(self, body: str, mode: int = 0o600) -> Path:
        path = self.dir / 'grafana-cloud.env'
        path.write_text(body)
        path.chmod(mode)
        return path

    def run_check(self, *args, env=None):
        run_env = {**os.environ}
        for key in ('GRAFANA_CLOUD_PROM_URL', 'GRAFANA_CLOUD_PROM_USER', 'GRAFANA_CLOUD_API_KEY'):
            run_env.pop(key, None)
        if env:
            run_env.update(env)
        return subprocess.run(['bash', str(CHECK_ENV), *args], capture_output=True, text=True, env=run_env)

    def test_accepts_valid_0600_and_0640_files(self):
        secret = 'glc_eyJvIjoiMTIzNDU2IiwibiI6InRlc3QtdG9rZW4iLCJrIjoiYWJjZGVmZ2hpamsifQ=='
        for mode, body in (
            (0o600, f'GRAFANA_CLOUD_PROM_URL=https://prometheus-prod-01.grafana.net/api/prom/push\nGRAFANA_CLOUD_PROM_USER=123456\nGRAFANA_CLOUD_API_KEY={secret}\n'),
            (0o640, f'# comment\nGRAFANA_CLOUD_PROM_URL="https://prometheus-prod-01.grafana.net/api/prom/push"\r\nGRAFANA_CLOUD_PROM_USER=\'123456\'\r\nGRAFANA_CLOUD_API_KEY="{secret}"\r\n'),
        ):
            path = self.write_env(body, mode=mode)
            res = self.run_check('--file', str(path))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn(secret, res.stdout + res.stderr)

    def test_rejects_world_readable_file(self):
        secret = 'glc_super_secret_token_value_1234567890'
        path = self.write_env(
            f'GRAFANA_CLOUD_PROM_URL=https://prometheus.grafana.net/api/prom/push\n'
            f'GRAFANA_CLOUD_PROM_USER=123456\n'
            f'GRAFANA_CLOUD_API_KEY={secret}\n',
            mode=0o644,
        )
        res = self.run_check('--file', str(path))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('world access must be off', res.stderr)
        self.assertNotIn(secret, res.stdout + res.stderr)

    def test_rejects_bad_values_without_leaking_secret(self):
        cases = [
            ('http://prometheus.grafana.net/push', '123456', 'glc_valid_secret_token_1234567890', 'https://'),
            ('https://prometheus.grafana.net/push', 'not-a-number', 'glc_valid_secret_token_1234567890', 'numeric'),
            ('https://prometheus.grafana.net/push', '123456', 'YOUR_API_TOKEN_HERE_1234567890', 'placeholder'),
            ('https://prometheus.grafana.net/push', '123456', 'short-token', 'short'),
        ]
        for url, user, key, expected in cases:
            with self.subTest(expected=expected):
                path = self.write_env(
                    f'GRAFANA_CLOUD_PROM_URL={url}\n'
                    f'GRAFANA_CLOUD_PROM_USER={user}\n'
                    f'GRAFANA_CLOUD_API_KEY={key}\n',
                )
                res = self.run_check('--file', str(path))
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(expected, res.stderr)
                self.assertNotIn(key, res.stdout + res.stderr)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.prefix = self.dir / 'root'
        self.bin = self.dir / 'bin'
        self.bin.mkdir()
        self.log = self.dir / 'calls.log'
        self.os_release = self.dir / 'os-release'
        self.os_release.write_text('ID=ubuntu\nVERSION_ID="24.04"\n')

        write_exe(self.bin / 'alloy', f'''#!/usr/bin/env bash
echo "alloy $*" >> "{self.log}"
if [ "${{STUB_ALLOY_VALIDATE_FAIL:-0}}" = "1" ]; then
  echo "invalid config" >&2
  exit 1
fi
''')
        write_exe(self.bin / 'systemctl', f'''#!/usr/bin/env bash
echo "systemctl $*" >> "{self.log}"
if [ "$1" = "is-active" ]; then
  [ "${{STUB_ALLOY_ACTIVE:-1}}" = "1" ]
  exit $?
fi
if [ "$1" = "list-unit-files" ]; then
  printf 'datadog-agent.service enabled\\ndatadog-agent-trace.service disabled\\n'
  exit 0
fi
''')
        write_exe(self.bin / 'apt-get', f'''#!/usr/bin/env bash
echo "apt-get $*" >> "{self.log}"
''')
        write_exe(self.bin / 'dpkg-query', f'''#!/usr/bin/env bash
echo "dpkg-query $*" >> "{self.log}"
printf 'datadog-agent\\ndatadog-apm-inject\\n'
''')
        write_exe(self.bin / 'curl', f'''#!/usr/bin/env bash
echo "curl $*" >> "{self.log}"
printf 'stub-gpg-key\\n'
''')
        write_exe(self.bin / 'gpg', f'''#!/usr/bin/env bash
cat >/dev/null
echo "gpg $*" >> "{self.log}"
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-o" ]; then
    printf 'dearmored\\n' > "$2"
    exit 0
  fi
  shift
done
''')

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, *args, **extra_env):
        env = {
            **os.environ,
            'PATH': f'{self.bin}:{os.environ["PATH"]}',
            'INSTALL_PREFIX': str(self.prefix),
            'OS_RELEASE': str(self.os_release),
            'ALLOY_BIN': str(self.bin / 'alloy'),
            **extra_env,
        }
        return subprocess.run(['bash', str(INSTALL), '--no-apt', *args], capture_output=True, text=True, env=env)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_refuses_non_ubuntu(self):
        self.os_release.write_text('ID=debian\nVERSION_ID="12"\n')
        res = self.run_install()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('expected Ubuntu', res.stderr)

    def test_install_without_credentials_validates_and_leaves_service_stopped(self):
        res = self.run_install()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.prefix / 'etc/alloy/config.alloy').is_file())
        self.assertTrue((self.prefix / 'etc/systemd/system/alloy.service.d/intent-monitoring.conf').is_file())
        defaults = (self.prefix / 'etc/default/alloy').read_text()
        self.assertIn('127.0.0.1:12345', defaults)
        self.assertIn('--disable-reporting', defaults)
        calls = self.calls()
        self.assertTrue(any(c.startswith('alloy validate ') for c in calls))
        self.assertIn('systemctl daemon-reload', calls)
        self.assertFalse(any('restart alloy.service' in c for c in calls))

    def test_install_with_valid_credentials_enables_and_restarts_service(self):
        env_dir = self.prefix / 'etc/alloy'
        env_dir.mkdir(parents=True)
        cred = env_dir / 'grafana-cloud.env'
        cred.write_text(
            'GRAFANA_CLOUD_PROM_URL=https://prometheus-prod-01.grafana.net/api/prom/push\n'
            'GRAFANA_CLOUD_PROM_USER=123456\n'
            'GRAFANA_CLOUD_API_KEY=glc_valid_secret_token_1234567890\n'
        )
        cred.chmod(0o600)
        res = self.run_install()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(stat.S_IMODE(cred.stat().st_mode), 0o640)
        calls = self.calls()
        self.assertIn('systemctl enable alloy.service', calls)
        self.assertIn('systemctl restart alloy.service', calls)
        self.assertIn('systemctl is-active --quiet alloy.service', calls)

    def test_failed_alloy_validate_aborts_before_overwriting_working_files_or_systemd(self):
        existing = {
            self.prefix / 'etc/alloy/config.alloy': '// previous working config\n',
            self.prefix / 'etc/default/alloy': 'CUSTOM_ARGS="--previous"\n',
            self.prefix / 'usr/local/lib/intent-monitoring/check-env.sh': '#!/bin/sh\n# previous\n',
            self.prefix / 'etc/systemd/system/alloy.service.d/intent-monitoring.conf': '[Service]\n# previous\n',
        }
        for path, content in existing.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        res = self.run_install(STUB_ALLOY_VALIDATE_FAIL='1')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('failed alloy validate', res.stderr)
        self.assertFalse(any(c.startswith('systemctl ') for c in self.calls()))
        for path, content in existing.items():
            self.assertEqual(path.read_text(), content, f'{path} should remain untouched on validation failure')

    def test_remove_datadog_refuses_when_alloy_inactive(self):
        res = self.run_install('--remove-datadog', STUB_ALLOY_ACTIVE='0')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('refusing --remove-datadog', res.stderr)

    def test_remove_datadog_stops_units_and_scrubs_only_datadog_preload(self):
        preload = self.prefix / 'etc/ld.so.preload'
        preload.parent.mkdir(parents=True, exist_ok=True)
        preload.write_text('/opt/datadog-packages/datadog-apm-inject/stable/inject/launcher.preload.so\n/usr/local/lib/keep-me.so\n')
        res = self.run_install('--remove-datadog', STUB_ALLOY_ACTIVE='1')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(preload.read_text(), '/usr/local/lib/keep-me.so\n')
        calls = self.calls()
        self.assertIn('systemctl disable --now datadog-agent.service', calls)
        self.assertIn('systemctl disable --now datadog-agent-trace.service', calls)

    def test_apt_install_passes_noninteractive_dpkg_conffile_flags_and_purge_skips_autoremove(self):
        env = {
            **os.environ,
            'PATH': f'{self.bin}:{os.environ["PATH"]}',
            'INSTALL_PREFIX': str(self.prefix),
            'OS_RELEASE': str(self.os_release),
            'ALLOY_BIN': str(self.bin / 'alloy'),
            'STUB_ALLOY_ACTIVE': '1',
        }
        res = subprocess.run(
            ['bash', str(INSTALL), '--upgrade', '--remove-datadog'],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        calls = self.calls()
        alloy_install = [c for c in calls if c.startswith('apt-get install') and c.endswith(' alloy')]
        self.assertEqual(len(alloy_install), 1, calls)
        self.assertIn('-o Dpkg::Options::=--force-confdef', alloy_install[0])
        self.assertIn('-o Dpkg::Options::=--force-confold', alloy_install[0])
        self.assertTrue(any(c.startswith('apt-get purge ') and 'datadog-agent' in c for c in calls), calls)
        self.assertFalse(any('autoremove' in c for c in calls), calls)


class RolloutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / 'bin'
        self.bin.mkdir()
        self.log = self.dir / 'ssh.jsonl'
        self.cred = self.dir / 'grafana-cloud.env'
        self.secret = 'glc_rollout_secret_token_9876543210'
        self.cred.write_text(
            'GRAFANA_CLOUD_PROM_URL=https://prometheus-prod-01.grafana.net/api/prom/push\n'
            'GRAFANA_CLOUD_PROM_USER=654321\n'
            f'GRAFANA_CLOUD_API_KEY={self.secret}\n'
        )
        self.cred.chmod(0o600)

        write_exe(self.bin / 'ssh', f'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
i = 0
while i < len(args) and args[i].startswith('-'):
    i += 2 if args[i] == '-o' else 1
target = args[i]
cmd = ' '.join(args[i + 1:])
stdin_data = sys.stdin.read() if 'grafana-cloud.env' in cmd else ''
with open({str(self.log)!r}, 'a') as fh:
    fh.write(json.dumps({{'target': target, 'cmd': cmd, 'stdin': stdin_data}}) + '\\n')
fail = os.environ.get('STUB_SSH_FAIL', '')
if fail:
    host, needle = fail.split(':', 1)
    if target == 'root@' + host and needle in cmd:
        sys.exit(1)
''')
        res = subprocess.run([sys.executable, '-S', '-B', str(FLEET_SLOTS), '--hosts'],
                             capture_output=True, text=True, check=True)
        self.fleet = res.stdout.splitlines() + ['intent1']

    def tearDown(self):
        self.tmp.cleanup()

    def run_rollout(self, *args, bash='bash', **extra_env):
        env = {
            **os.environ,
            'PATH': f'{self.bin}:{os.environ["PATH"]}',
            **extra_env,
        }
        return subprocess.run([bash, str(ROLLOUT), *args], capture_output=True, text=True, env=env)

    def ssh_calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]

    def test_rollout_covers_runner_fleet_plus_intent1(self):
        self.assertEqual(len(self.fleet), 7, 'intent-cache, intent-ci1..5, and intent1')
        res = self.run_rollout()
        self.assertEqual(res.returncode, 0, res.stderr)
        targets = [c['target'] for c in self.ssh_calls()]
        expected = [f'root@{h}' for h in self.fleet for _ in range(2)]
        self.assertEqual(targets, expected)

    def test_credentials_streamed_via_stdin_and_never_in_argv(self):
        res = self.run_rollout('--credentials-file', str(self.cred), 'intent-ci5', 'intent1')
        self.assertEqual(res.returncode, 0, res.stderr)
        calls = self.ssh_calls()
        self.assertEqual(len(calls), 6)
        for call in calls:
            self.assertNotIn(self.secret, call['cmd'])
        cred_calls = [c for c in calls if 'grafana-cloud.env' in c['cmd']]
        self.assertEqual(len(cred_calls), 2)
        for call in cred_calls:
            self.assertIn(self.secret, call['stdin'])
            self.assertIn('mktemp /etc/alloy/grafana-cloud.env.tmp.XXXXXX', call['cmd'])
            self.assertIn('chown 0:alloy "$tmp" && chmod 640 "$tmp"', call['cmd'])
            self.assertIn('mv -f "$tmp" /etc/alloy/grafana-cloud.env', call['cmd'])

    def test_rejects_unknown_host_and_prints_resume_on_failure(self):
        res = self.run_rollout('no-such-host')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("unknown host 'no-such-host'", res.stderr)

        res = self.run_rollout('--remove-datadog', 'intent-ci4', 'intent-ci5', 'intent1',
                               STUB_SSH_FAIL='intent-ci5:install.sh')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('infra/monitoring/rollout.sh --remove-datadog intent-ci5 intent1', res.stderr)

    def test_failing_fleet_discovery_aborts_without_falling_back_to_extra_hosts(self):
        broken = self.dir / 'broken_fleet.py'
        broken.write_text('import sys; sys.exit(1)\n')
        res = self.run_rollout(MONITORING_FLEET_SCRIPT=str(broken))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('fleet discovery failed', res.stderr)
        self.assertEqual(self.ssh_calls(), [])

        empty = self.dir / 'empty_fleet.py'
        empty.write_text('print("")\n')
        res = self.run_rollout(MONITORING_FLEET_SCRIPT=str(empty))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('fleet discovery returned no hosts', res.stderr)
        self.assertEqual(self.ssh_calls(), [])

    def test_rollout_runs_under_bash_3(self):
        if not BASH3:
            if REQUIRE_BASH3:
                self.fail('no Bash 3 interpreter found and REQUIRE_BASH3 is set (make bash3, or BASH3_BIN)')
            self.skipTest('needs Bash 3.2 (make bash3, or BASH3_BIN)')
        res = self.run_rollout(bash=BASH3)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.ssh_calls()), 2 * len(self.fleet))
        self.log.write_text('')
        res = self.run_rollout('intent-ci5', 'intent1', bash=BASH3, STUB_SSH_FAIL='intent1:install.sh')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('rollout.sh intent1', res.stderr)
        self.assertNotIn('unbound', res.stderr)


if __name__ == '__main__':
    unittest.main()
