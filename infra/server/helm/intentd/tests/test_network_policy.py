#!/usr/bin/env python3
"""Tests for NetworkPolicy rendering, EKS VPC CNI enforcement parity, and NOTES.txt.

Renders the chart with the pinned helm (HELM_BIN, else `helm` on PATH; skipped
without one unless REQUIRE_HELM=1) and verifies:
  1. Default rendering creates NetworkPolicies for server and accounts (and
     repos when repos.enabled=true), and omits them when networkPolicy.enabled=false.
  2. When the chart enables NetworkPolicies by default, Terraform's EKS vpc-cni
     addon in infra/server/terraform/eks.tf sets enableNetworkPolicy = "true"
     so EKS actually enforces them.
  3. NOTES.txt prints the intentd-repos summary and rollout command when
     repos.enabled=true and omits them when repos.enabled=false.

check.sh runs this.
"""
from pathlib import Path
import re
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
TERRAFORM_EKS = HERE.parents[2] / 'terraform' / 'eks.tf'
STAGING_VALUES = HERE.parents[1] / 'staging.values.yaml'
sys.path.insert(0, str(HERE))
import test_certs_secrets as base  # noqa: E402


def strip_hcl_comments(text):
    out = []
    for line in text.splitlines():
        out.append(re.sub(r'(#|//).*$', '', line))
    return '\n'.join(out)


def extract_hcl_block(text, block_start_pattern):
    m = re.search(block_start_pattern, text)
    if not m:
        return None
    depth = 0
    start = m.end() - 1
    for i in range(start, len(text)):
        ch = text[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def render_notes(overrides=None):
    vals = dict(base.REQUIRED)
    if overrides:
        vals.update(overrides)
    args = [base.HELM, 'install', 'intentd', str(base.CHART), '--dry-run=client', '--namespace', base.NS]
    for k, v in vals.items():
        if isinstance(v, bool):
            v = 'true' if v else 'false'
        args += ['--set-string' if k == 'imageSha' else '--set', f'{k}={v}']
    res = subprocess.run(args, capture_output=True, text=True, check=True)
    _, sep, notes = res.stdout.partition('\nNOTES:\n')
    if not sep:
        raise AssertionError('helm install --dry-run=client output missing NOTES section')
    return notes


@unittest.skipUnless(base.HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class NetworkPolicyAndEksParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.default_docs = base.render()
        cls.repos_docs = base.render({'repos.enabled': True})

    def test_default_renders_server_and_accounts_network_policies(self):
        nps = base.by_kind(self.default_docs, 'NetworkPolicy')
        self.assertIn('intentd-server', nps)
        self.assertIn('intentd-accounts', nps)

    def test_network_policy_disabled_omits_workload_policies(self):
        docs = base.render({'networkPolicy.enabled': False, 'repos.enabled': True})
        nps = base.by_kind(docs, 'NetworkPolicy')
        for name in ('intentd-server', 'intentd-accounts', 'intentd-repos'):
            self.assertNotIn(name, nps)

    def test_repos_enabled_renders_repos_network_policy(self):
        nps = base.by_kind(self.repos_docs, 'NetworkPolicy')
        self.assertIn('intentd-repos', nps)

    def test_eks_vpc_cni_enables_network_policy_when_chart_renders_policies(self):
        nps = base.by_kind(self.default_docs, 'NetworkPolicy')
        self.assertTrue(nps, 'expected default chart render to include NetworkPolicies')
        self.assertTrue(TERRAFORM_EKS.is_file(), f'missing {TERRAFORM_EKS}')

        eks_hcl = strip_hcl_comments(TERRAFORM_EKS.read_text(encoding='utf-8'))
        vpc_cni_block = extract_hcl_block(eks_hcl, r'\bvpc-cni\s*=\s*\{')
        self.assertIsNotNone(vpc_cni_block, 'eks.tf must declare the vpc-cni addon')
        cfg_block = extract_hcl_block(vpc_cni_block, r'\bconfiguration_values\s*=\s*jsonencode\s*\(\s*\{')
        self.assertIsNotNone(
            cfg_block,
            'eks.tf vpc-cni addon must set configuration_values = jsonencode({...}) when networkPolicy.enabled is true',
        )
        self.assertRegex(
            cfg_block,
            r'\benableNetworkPolicy\s*=\s*"true"',
            'eks.tf vpc-cni configuration_values must set enableNetworkPolicy = "true"',
        )

    def test_staging_values_enables_repos(self):
        staging_text = STAGING_VALUES.read_text(encoding='utf-8')
        self.assertRegex(staging_text, r'(?ms)^repos:\s*\n\s+enabled:\s*true\b')

    def test_notes_includes_repos_only_when_enabled(self):
        notes_default = render_notes()
        self.assertIn('rollout status deploy/intentd-server', notes_default)
        self.assertIn('rollout status deploy/intentd-router', notes_default)
        self.assertIn('rollout status deploy/intentd-accounts', notes_default)
        self.assertNotIn('deploy/intentd-repos', notes_default)

        notes_repos = render_notes({'repos.enabled': True})
        self.assertIn('Repos: intentd-repos', notes_repos)
        self.assertIn('rollout status deploy/intentd-repos', notes_repos)


if __name__ == '__main__':
    unittest.main()
