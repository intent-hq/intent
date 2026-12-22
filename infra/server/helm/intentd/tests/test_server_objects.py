#!/usr/bin/env python3
"""Tests for the intentd-server ServiceAccount (IRSA) and object-storage env vars (A7 §5).

Renders the chart with the pinned helm (HELM_BIN, else `helm` on PATH; skipped
without one unless REQUIRE_HELM=1). check.sh runs it.
"""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_certs_secrets as base  # noqa: E402


def env_map(container):
    return {e['name']: e.get('value') for e in container.get('env', [])}


@unittest.skipUnless(base.HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class ServerObjectsDefaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = base.render()

    def test_service_account_created_without_irsa_annotation_by_default(self):
        sa = base.by_kind(self.docs, 'ServiceAccount')['intentd-server']
        self.assertFalse(sa['automountServiceAccountToken'])
        self.assertNotIn('eks.amazonaws.com/role-arn', sa['metadata'].get('annotations', {}))

        dep = base.by_kind(self.docs, 'Deployment')['intentd-server']
        pod = dep['spec']['template']['spec']
        self.assertEqual(pod['serviceAccountName'], 'intentd-server')
        self.assertFalse(pod['automountServiceAccountToken'])

    def test_no_object_storage_env_vars_by_default(self):
        dep = base.by_kind(self.docs, 'Deployment')['intentd-server']
        env = env_map(dep['spec']['template']['spec']['containers'][0])
        for name in (
            'INTENTD_OBJECTS_S3_BUCKET',
            'INTENTD_OBJECTS_S3_REGION',
            'INTENTD_OBJECTS_TENANT_ROLE_ARN',
            'INTENTD_OBJECTS_KMS_KEY_ARN',
        ):
            self.assertNotIn(name, env)


@unittest.skipUnless(base.HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class ServerObjectsConfigured(unittest.TestCase):
    ROLE_ARN = 'arn:aws:iam::111111111111:role/intent-staging-server'
    TENANT_ROLE_ARN = 'arn:aws:iam::111111111111:role/intent-staging-server-tenant'
    KMS_KEY_ARN = 'arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000000'

    @classmethod
    def setUpClass(cls):
        cls.docs = base.render({
            'server.serviceAccount.roleArn': cls.ROLE_ARN,
            'server.objects.bucket': 'intent-staging-objects',
            'server.objects.tenantRoleArn': cls.TENANT_ROLE_ARN,
            'server.objects.kmsKeyArn': cls.KMS_KEY_ARN,
        })

    def test_service_account_carries_irsa_annotation(self):
        sa = base.by_kind(self.docs, 'ServiceAccount')['intentd-server']
        self.assertEqual(sa['metadata']['annotations']['eks.amazonaws.com/role-arn'], self.ROLE_ARN)
        self.assertFalse(sa['automountServiceAccountToken'])

    def test_server_deployment_wires_object_storage_env_vars(self):
        dep = base.by_kind(self.docs, 'Deployment')['intentd-server']
        pod = dep['spec']['template']['spec']
        self.assertEqual(pod['serviceAccountName'], 'intentd-server')
        self.assertFalse(pod['automountServiceAccountToken'])

        env = env_map(pod['containers'][0])
        self.assertEqual(env['INTENTD_OBJECTS_S3_BUCKET'], 'intent-staging-objects')
        self.assertEqual(env['INTENTD_OBJECTS_S3_REGION'], 'us-east-2')
        self.assertEqual(env['INTENTD_OBJECTS_TENANT_ROLE_ARN'], self.TENANT_ROLE_ARN)
        self.assertEqual(env['INTENTD_OBJECTS_KMS_KEY_ARN'], self.KMS_KEY_ARN)

    def test_region_override_and_external_service_account(self):
        docs = base.render({
            'server.serviceAccount.create': False,
            'server.serviceAccount.name': 'custom-server-sa',
            'server.objects.bucket': 'intent-staging-objects',
            'server.objects.region': 'us-west-2',
        })
        self.assertNotIn('intentd-server', base.by_kind(docs, 'ServiceAccount'))
        self.assertNotIn('custom-server-sa', base.by_kind(docs, 'ServiceAccount'))
        dep = base.by_kind(docs, 'Deployment')['intentd-server']
        pod = dep['spec']['template']['spec']
        self.assertEqual(pod['serviceAccountName'], 'custom-server-sa')
        env = env_map(pod['containers'][0])
        self.assertEqual(env['INTENTD_OBJECTS_S3_REGION'], 'us-west-2')

    def test_annotations_merge_and_optional_kms_key_omitted(self):
        docs = base.render({
            'server.serviceAccount.roleArn': self.ROLE_ARN,
            'server.serviceAccount.annotations.example\\.com/team': 'platform',
            'server.objects.bucket': 'intent-staging-objects',
            'server.objects.tenantRoleArn': self.TENANT_ROLE_ARN,
        })
        sa = base.by_kind(docs, 'ServiceAccount')['intentd-server']
        self.assertEqual(sa['metadata']['annotations']['eks.amazonaws.com/role-arn'], self.ROLE_ARN)
        self.assertEqual(sa['metadata']['annotations']['example.com/team'], 'platform')

        dep = base.by_kind(docs, 'Deployment')['intentd-server']
        env = env_map(dep['spec']['template']['spec']['containers'][0])
        self.assertEqual(env['INTENTD_OBJECTS_S3_BUCKET'], 'intent-staging-objects')
        self.assertEqual(env['INTENTD_OBJECTS_S3_REGION'], 'us-east-2')
        self.assertEqual(env['INTENTD_OBJECTS_TENANT_ROLE_ARN'], self.TENANT_ROLE_ARN)
        self.assertNotIn('INTENTD_OBJECTS_KMS_KEY_ARN', env)

    def test_invalid_values_are_refused(self):
        for key, bad in [
            ('server.serviceAccount.roleArn', 'not-an-arn'),
            ('server.objects.tenantRoleArn', 'not-an-arn'),
            ('server.objects.kmsKeyArn', 'not-an-arn'),
        ]:
            with self.subTest(key=key), self.assertRaises(base.RenderError):
                base.render({key: bad})


if __name__ == '__main__':
    unittest.main()
