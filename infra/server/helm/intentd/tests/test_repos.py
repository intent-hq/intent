#!/usr/bin/env python3
"""Tests for the intentd-repos workload, certificate, NetworkPolicy and server wiring.

Renders the chart with the pinned helm (HELM_BIN, else `helm` on PATH; skipped
without one unless REQUIRE_HELM=1). check.sh runs it.
"""
from pathlib import Path
import os
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_certs_secrets as base  # noqa: E402


def env_map(container):
    return {e['name']: e.get('value') for e in container.get('env', [])}


@unittest.skipUnless(base.HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class ReposDisabledByDefault(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = base.render()

    def test_no_repos_resources_rendered_by_default(self):
        for kind in ('Deployment', 'Service', 'ServiceAccount', 'PodDisruptionBudget', 'NetworkPolicy'):
            self.assertNotIn('intentd-repos', base.by_kind(self.docs, kind), kind)
        self.assertNotIn('intentd-repos-mtls', base.by_kind(self.docs, 'Certificate'))

    def test_server_has_no_repos_url_when_disabled(self):
        server = base.by_kind(self.docs, 'Deployment')['intentd-server']
        env = env_map(server['spec']['template']['spec']['containers'][0])
        self.assertNotIn('INTENTD_REPOS_URL', env)


@unittest.skipUnless(base.HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class ReposEnabled(unittest.TestCase):
    ROLE_ARN = 'arn:aws:iam::111111111111:role/intent-staging-repos'
    TENANT_ROLE_ARN = 'arn:aws:iam::111111111111:role/intent-staging-repos-tenant'
    KMS_KEY_ARN = 'arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000000'

    @classmethod
    def setUpClass(cls):
        cls.docs = base.render({
            'repos.enabled': True,
            'repos.serviceAccount.roleArn': cls.ROLE_ARN,
            'repos.bucket': 'intent-staging-objects',
            'repos.tenantRoleArn': cls.TENANT_ROLE_ARN,
            'repos.kmsKeyArn': cls.KMS_KEY_ARN,
        })

    def test_deployment_and_ephemeral_cache_volume(self):
        dep = base.by_kind(self.docs, 'Deployment')['intentd-repos']
        pod = dep['spec']['template']['spec']
        self.assertEqual(pod['serviceAccountName'], 'intentd-repos')
        self.assertFalse(pod['automountServiceAccountToken'])
        container = pod['containers'][0]
        self.assertEqual(container['image'], f'ghcr.io/intent-hq/intentd-repos:{base.REQUIRED["imageSha"]}')

        volumes = {v['name']: v for v in pod['volumes']}
        self.assertIn('cache', volumes)
        self.assertEqual(volumes['cache']['emptyDir']['sizeLimit'], '10Gi')
        mounts = {m['name']: m for m in container['volumeMounts']}
        self.assertEqual(mounts['cache']['mountPath'], '/var/cache/intentd-repos')

        env = env_map(container)
        self.assertEqual(env['INTENTD_REPOS_CACHE_DIR'], '/var/cache/intentd-repos')
        self.assertEqual(env['INTENTD_REPOS_S3_BUCKET'], 'intent-staging-objects')
        self.assertEqual(env['INTENTD_REPOS_S3_REGION'], 'us-east-2')
        self.assertEqual(env['INTENTD_REPOS_TENANT_ROLE_ARN'], self.TENANT_ROLE_ARN)
        self.assertEqual(env['INTENTD_REPOS_KMS_KEY_ARN'], self.KMS_KEY_ARN)

        reload_ann = dep['metadata']['annotations']['secret.reloader.stakater.com/reload']
        self.assertIn('intentd-repos-mtls', reload_ann)
        self.assertIn('intentd-neki-pooler', reload_ann)

    def test_service_account_carries_irsa_annotation(self):
        sa = base.by_kind(self.docs, 'ServiceAccount')['intentd-repos']
        self.assertEqual(sa['metadata']['annotations']['eks.amazonaws.com/role-arn'], self.ROLE_ARN)

    def test_internal_certificate_has_repos_role_san(self):
        spec = base.by_kind(self.docs, 'Certificate')['intentd-repos-mtls']['spec']
        self.assertEqual(spec['secretName'], 'intentd-repos-mtls')
        self.assertEqual(spec['uris'], ['urn:intent:peer:repos'])
        self.assertEqual(spec['issuerRef'], {'group': 'cert-manager.io', 'kind': 'Issuer', 'name': 'intentd-internal-ca'})
        self.assertEqual(spec['usages'], ['digital signature', 'server auth'])
        for name in ['intentd-repos', f'intentd-repos.{base.NS}.svc', f'intentd-repos.{base.NS}.svc.cluster.local']:
            self.assertIn(name, spec['dnsNames'])

    def test_network_policy_admits_only_server_pods(self):
        np = base.by_kind(self.docs, 'NetworkPolicy')['intentd-repos']['spec']
        self.assertEqual(np['podSelector']['matchLabels']['app.kubernetes.io/name'], 'intentd-repos')
        self.assertEqual(np['policyTypes'], ['Ingress'])
        [rule] = np['ingress']
        [peer] = rule['from']
        self.assertEqual(peer['podSelector']['matchLabels']['app.kubernetes.io/name'], 'intentd-server')
        self.assertEqual(rule['ports'], [{'port': 'internal', 'protocol': 'TCP'}])

    def test_server_gets_intentd_repos_url(self):
        server = base.by_kind(self.docs, 'Deployment')['intentd-server']
        env = env_map(server['spec']['template']['spec']['containers'][0])
        self.assertEqual(env['INTENTD_REPOS_URL'], f'https://intentd-repos.{base.NS}.svc:8444')

    def test_service_and_pdb(self):
        svc = base.by_kind(self.docs, 'Service')['intentd-repos']['spec']
        self.assertEqual(svc['type'], 'ClusterIP')
        self.assertEqual(svc['ports'], [{'name': 'internal', 'port': 8444, 'targetPort': 'internal', 'protocol': 'TCP'}])
        pdb = base.by_kind(self.docs, 'PodDisruptionBudget')['intentd-repos']['spec']
        self.assertEqual(pdb['maxUnavailable'], 1)
        self.assertEqual(pdb['selector']['matchLabels']['app.kubernetes.io/name'], 'intentd-repos')

    def test_invalid_values_are_refused(self):
        for key, bad in [
            ('repos.serviceAccount.roleArn', 'not-an-arn'),
            ('repos.tenantRoleArn', 'not-an-arn'),
            ('repos.kmsKeyArn', 'not-an-arn'),
            ('repos.terminationGracePeriodSeconds', 10),
        ]:
            with self.subTest(key=key), self.assertRaises(base.RenderError):
                base.render({'repos.enabled': True, key: bad})


if __name__ == '__main__':
    unittest.main()
