#!/usr/bin/env python3
"""Tests for the chart's certificates and secrets (templates/certs, templates/secrets).

Renders the chart with the pinned helm (HELM_BIN, else `helm` on PATH; skipped
without one unless REQUIRE_HELM=1) and checks the Secret contract the
workloads depend on (../../README.md): certificate role SANs, DNS names and
usages, the External Secrets and their Secrets Manager names (against the
Terraform secret list), the first-install hooks, required values, and the
`helm test` role-check script against a stubbed curl. check.sh runs it.

Standard library only: rendered YAML is turned into JSON by helm itself
(a throwaway chart whose template is `toJson` of the documents).
"""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CHART = Path(os.environ.get('CHART_DIR') or HERE.parent).resolve()
TERRAFORM_VARIABLES = HERE.parents[2] / 'terraform' / 'variables.tf'
ROLE_TEST = CHART / 'files' / 'role-test.sh'
NS = 'intent'

REQUIRED = {
    'imageSha': '0123456789abcdef0123456789abcdef01234567',
    'router.targetGroupBinding.targetGroupARN': 'arn:aws:elasticloadbalancing:us-east-2:0:targetgroup/r/0',
    'accounts.targetGroupBinding.targetGroupARN': 'arn:aws:elasticloadbalancing:us-east-2:0:targetgroup/a/0',
    'certs.public.acme.email': 'ops@example.com',
    'certs.public.route53.hostedZoneID': 'Z0123456789',
    'global.environment': 'staging',
    'global.region': 'us-east-2',
}

# The D3 Secret contract: Kubernetes Secret -> (Secrets Manager short name, keys).
EXTERNAL_SECRETS = {
    'intentd-internal-ca': ('internal-ca', {'tls.crt', 'tls.key'}),
    'intentd-server-keyring': ('server-keyring', {'keys', 'active'}),
    'intentd-accounts-keyring': ('accounts-signing-keys', {'keys', 'active'}),
    'intentd-nats-creds-server': ('nats-creds', {'nats.creds'}),
    'intentd-nats-creds-router': ('nats-creds', {'nats.creds'}),
    'intentd-nats-creds-accounts': ('nats-creds', {'nats.creds'}),
    'intentd-nats-auth': ('nats-creds', {'auth.conf'}),
    'intentd-neki-pooler': ('neki-pooler-url', {'url'}),
    'intentd-neki-direct': ('neki-direct-url', {'url'}),
    'intentd-neki-provisioner': ('neki-provisioner-url', {'url'}),
    'intentd-accounts-db-pooler': ('accounts-db-pooler-url', {'url'}),
    'intentd-accounts-db-direct': ('accounts-db-direct-url', {'url'}),
    'intentd-accounts-oauth': ('accounts-oauth', {
        'INTENTD_ACCOUNTS_GITHUB_CLIENT_ID', 'INTENTD_ACCOUNTS_GITHUB_CLIENT_SECRET',
        'INTENTD_ACCOUNTS_GOOGLE_CLIENT_ID', 'INTENTD_ACCOUNTS_GOOGLE_CLIENT_SECRET',
    }),
}


def helm_bin():
    path = os.environ.get('HELM_BIN') or shutil.which('helm')
    if path:
        return path
    if os.environ.get('REQUIRE_HELM') == '1':
        raise RuntimeError('REQUIRE_HELM=1 but no helm (set HELM_BIN)')
    return None


HELM = helm_bin()


def helm(*args):
    return subprocess.run([HELM, *args], capture_output=True, text=True, check=False)


def render(values=None, unset=(), extra_templates=None):
    """Render the chart; return the list of documents (dicts)."""
    sets = dict(REQUIRED)
    sets.update(values or {})
    for key in unset:
        sets.pop(key, None)
    with tempfile.TemporaryDirectory() as tmp:
        chart = CHART
        if extra_templates:
            chart = Path(tmp) / 'chart'
            shutil.copytree(CHART, chart)
            for name, body in extra_templates.items():
                (chart / 'templates' / name).write_text(body)
        args = ['template', 't', str(chart), '--namespace', NS]
        for key, value in sets.items():
            if isinstance(value, str):
                args += ['--set-string', f'{key}={value}']
            else:
                args += ['--set-json', f'{key}={json.dumps(value)}']
        out = helm(*args)
        if out.returncode != 0:
            raise RenderError(out.stderr)
        return to_json(out.stdout, Path(tmp))


class RenderError(Exception):
    pass


def to_json(text, tmp):
    docs = [d for d in re.split(r'^---\s*$', text, flags=re.M) if d.strip()]
    conv = tmp / 'tojson'
    (conv / 'templates').mkdir(parents=True)
    (conv / 'Chart.yaml').write_text('apiVersion: v2\nname: tojson\nversion: 0.0.0\n')
    lines = ['docs:']
    for doc in docs:
        lines.append('  - |-')
        lines.extend('    ' + line for line in doc.strip('\n').splitlines())
    (conv / 'docs.yaml').write_text('\n'.join(lines) + '\n')
    # Each document is a YAML string; the template parses them with fromYaml
    # and prints one JSON object (helm parses a template's output as a map).
    (conv / 'templates' / 'out.yaml').write_text(
        '{{- $out := list }}{{- range .Values.docs }}{{- $out = append $out (fromYaml .) }}{{- end }}'
        '{{ toJson (dict "kind" "Dump" "items" $out) }}\n')
    out = helm('template', 'x', str(conv), '-f', str(conv / 'docs.yaml'))
    if out.returncode != 0:
        raise RuntimeError(out.stderr)
    body = out.stdout.split('\n', 2)[2] if out.stdout.startswith('---') else out.stdout
    return [d for d in json.loads(body)['items'] if d]


def by_kind(docs, kind):
    return {d['metadata']['name']: d for d in docs if d.get('kind') == kind}


def terraform_secret_names():
    text = TERRAFORM_VARIABLES.read_text()
    block = re.search(r'variable "secret_names" \{.*?default = \[(.*?)\]', text, re.S)
    return set(re.findall(r'"([a-z0-9-]+)"', block.group(1)))


@unittest.skipUnless(HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class Certificates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render()
        cls.certs = by_kind(cls.docs, 'Certificate')

    def spec(self, name):
        self.assertIn(name, self.certs)
        return self.certs[name]['spec']

    def test_each_internal_leaf_comes_from_the_internal_ca_and_rotates_its_key(self):
        issuers = by_kind(self.docs, 'Issuer')
        self.assertEqual(set(issuers), {'intentd-internal-ca'})
        self.assertEqual(issuers['intentd-internal-ca']['spec'], {'ca': {'secretName': 'intentd-internal-ca'}})
        for name in ['intentd-router-mtls', 'intentd-server-mtls', 'intentd-accounts-internal-tls',
                     'intentd-nats-tls', 'intentd-role-test-norole', 'intentd-role-test-unknown',
                     'intentd-role-test-as-router', 'intentd-role-test-as-server']:
            spec = self.spec(name)
            self.assertEqual(spec['secretName'], name)
            self.assertEqual(spec['issuerRef'], {'group': 'cert-manager.io', 'kind': 'Issuer', 'name': 'intentd-internal-ca'})
            self.assertEqual(spec['privateKey'], {'algorithm': 'ECDSA', 'size': 256, 'encoding': 'PKCS8', 'rotationPolicy': 'Always'})
            self.assertEqual((spec['duration'], spec['renewBefore']), ('2160h', '720h'))

    def test_router_certificate_is_a_router_client_only(self):
        spec = self.spec('intentd-router-mtls')
        self.assertEqual(spec['uris'], ['urn:intent:peer:router'])
        self.assertNotIn('dnsNames', spec)
        self.assertEqual(spec['usages'], ['digital signature', 'client auth'])

    def test_server_certificate_names_the_internal_host_and_both_usages(self):
        spec = self.spec('intentd-server-mtls')
        self.assertEqual(spec['uris'], ['urn:intent:peer:server'])
        # Routers and peers verify INTENTD_*_SERVER_NAME=intentd-server.internal.
        self.assertEqual(spec['dnsNames'], ['intentd-server.internal'])
        self.assertEqual(set(spec['usages']), {'digital signature', 'server auth', 'client auth'})

    def test_accounts_internal_certificate_names_its_service_and_carries_no_role(self):
        spec = self.spec('intentd-accounts-internal-tls')
        self.assertNotIn('uris', spec)
        for name in ['intentd-accounts-internal', f'intentd-accounts-internal.{NS}.svc',
                     f'intentd-accounts-internal.{NS}.svc.cluster.local']:
            self.assertIn(name, spec['dnsNames'])
        self.assertEqual(spec['usages'], ['digital signature', 'server auth'])

    def test_nats_certificate_covers_clients_and_routes(self):
        spec = self.spec('intentd-nats-tls')
        for name in [f'intentd-nats.{NS}.svc', f'*.intentd-nats-headless.{NS}.svc',
                     f'*.intentd-nats-headless.{NS}.svc.cluster.local']:
            self.assertIn(name, spec['dnsNames'])
        self.assertIn('client auth', spec['usages'])

    def test_role_test_certificates_carry_no_known_role(self):
        self.assertNotIn('uris', self.spec('intentd-role-test-norole'))
        self.assertEqual(self.spec('intentd-role-test-unknown')['uris'], ['urn:intent:peer:admin'])

    def test_role_test_pod_holds_only_test_certificates(self):
        # The curl image must never hold the workloads' private keys.
        for role in ['router', 'server']:
            spec = self.spec(f'intentd-role-test-as-{role}')
            self.assertEqual(spec['uris'], [f'urn:intent:peer:{role}'])
            self.assertEqual(spec['usages'], ['digital signature', 'client auth'])
        pod = by_kind(self.docs, 'Pod')['intentd-role-test']['spec']
        secrets = {v['name']: v['secret']['secretName'] for v in pod['volumes'] if 'secret' in v}
        self.assertEqual(secrets, {
            'router': 'intentd-role-test-as-router', 'server': 'intentd-role-test-as-server',
            'norole': 'intentd-role-test-norole', 'unknown': 'intentd-role-test-unknown',
        })

    def test_the_wildcard_comes_from_lets_encrypt_through_route53(self):
        spec = self.spec('intentd-router-cloud-tls')
        self.assertEqual(spec['dnsNames'], ['*.cloud.intentapp.dev'])
        issuer_name = f'intentd-{NS}-letsencrypt'
        self.assertEqual(spec['issuerRef']['kind'], 'ClusterIssuer')
        self.assertEqual(spec['issuerRef']['name'], issuer_name)
        acme = by_kind(self.docs, 'ClusterIssuer')[issuer_name]['spec']['acme']
        self.assertEqual(acme['server'], 'https://acme-v02.api.letsencrypt.org/directory')
        self.assertEqual(acme['email'], 'ops@example.com')
        [solver] = acme['solvers']
        self.assertEqual(solver['selector'], {'dnsZones': ['cloud.intentapp.dev']})
        # No credentials: cert-manager's IRSA role (ambient), scoped in Terraform.
        self.assertEqual(solver['dns01'], {'route53': {'region': 'us-east-2', 'hostedZoneID': 'Z0123456789'}})

    def test_role_test_runs_only_under_helm_test(self):
        pod = by_kind(self.docs, 'Pod')['intentd-role-test']
        self.assertFalse(pod['spec']['automountServiceAccountToken'])
        self.assertEqual(by_kind(self.docs, 'ConfigMap')['intentd-role-test']['data']['role-test.sh'],
                         ROLE_TEST.read_text().rstrip('\n'))
        env = {e['name']: e['value'] for e in pod['spec']['containers'][0]['env']}
        self.assertEqual(env, {
            'SERVER_ADDR': f'intentd-role-test-server.{NS}.svc:5192',
            'SERVER_NAME': 'intentd-server.internal',
            'SERVER_PORT': '5192',
            'ACCOUNTS_URL': f'https://intentd-accounts-internal.{NS}.svc:8443',
        })
        # The test's Service and NetworkPolicies exist only during `helm test`.
        hooked = [pod, by_kind(self.docs, 'ConfigMap')['intentd-role-test'],
                  by_kind(self.docs, 'Service')['intentd-role-test-server']]
        hooked += [p for n, p in by_kind(self.docs, 'NetworkPolicy').items() if n.startswith('intentd-role-test')]
        self.assertEqual(len(hooked), 5)
        for doc in hooked:
            self.assertEqual(doc['metadata']['annotations']['helm.sh/hook'], 'test', doc['metadata']['name'])

    def test_role_test_network_policies_admit_only_the_test_pod(self):
        policies = by_kind(self.docs, 'NetworkPolicy')
        test_pod = by_kind(self.docs, 'Pod')['intentd-role-test']['metadata']['labels']
        for name, target in [('intentd-role-test-server', 'intentd-server'),
                             ('intentd-role-test-accounts', 'intentd-accounts')]:
            spec = policies[name]['spec']
            self.assertEqual(spec['podSelector']['matchLabels']['app.kubernetes.io/name'], target)
            [rule] = spec['ingress']
            [peer] = rule['from']
            for key, value in peer['podSelector']['matchLabels'].items():
                self.assertEqual(test_pod[key], value)
            self.assertEqual(rule['ports'], [{'port': 'internal', 'protocol': 'TCP'}])


@unittest.skipUnless(HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class Values(unittest.TestCase):
    def test_required_values_name_what_is_missing(self):
        for key, hint in [('certs.public.route53.hostedZoneID', 'cloud_zone_id'),
                          ('certs.public.acme.email', 'certs.public.acme.email'),
                          ('global.environment', 'secrets_manager_prefix')]:
            with self.subTest(key=key):
                with self.assertRaises(RenderError) as err:
                    render(unset=[key])
                self.assertIn(hint, str(err.exception))
        with self.assertRaises(RenderError) as err:
            render({'cloud.domain': ''})
        self.assertIn('cloud.domain', str(err.exception))
        with self.assertRaises(RenderError) as err:
            render(unset=['global.region'])
        self.assertIn('global.region', str(err.exception))

    def test_prefix_and_regions_follow_global(self):
        docs = render({'global.environment': 'blue', 'global.region': 'eu-west-1'})
        self.assertEqual(by_kind(docs, 'SecretStore')['intentd-aws']['spec']['provider']['aws']['region'], 'eu-west-1')
        [solver] = by_kind(docs, 'ClusterIssuer')[f'intentd-{NS}-letsencrypt']['spec']['acme']['solvers']
        self.assertEqual(solver['dns01']['route53']['region'], 'eu-west-1')
        for es in by_kind(docs, 'ExternalSecret').values():
            for d in es['spec']['data']:
                self.assertTrue(d['remoteRef']['key'].startswith('intent/blue/'), d['remoteRef']['key'])

    def test_explicit_prefix_and_regions_win_over_global(self):
        docs = render({'secrets.prefix': 'intent/other', 'secrets.region': 'us-west-2',
                       'certs.public.route53.region': 'us-east-1'})
        self.assertEqual(by_kind(docs, 'SecretStore')['intentd-aws']['spec']['provider']['aws']['region'], 'us-west-2')
        [solver] = by_kind(docs, 'ClusterIssuer')[f'intentd-{NS}-letsencrypt']['spec']['acme']['solvers']
        self.assertEqual(solver['dns01']['route53']['region'], 'us-east-1')
        for es in by_kind(docs, 'ExternalSecret').values():
            for d in es['spec']['data']:
                self.assertTrue(d['remoteRef']['key'].startswith('intent/other/'), d['remoteRef']['key'])

    def test_public_certificate_can_be_turned_off_without_its_values(self):
        docs = render({'certs.public.enabled': False},
                      unset=['certs.public.acme.email', 'certs.public.route53.hostedZoneID'])
        self.assertNotIn('intentd-router-cloud-tls', by_kind(docs, 'Certificate'))
        self.assertEqual(by_kind(docs, 'ClusterIssuer'), {})

    def test_switches_remove_their_resources(self):
        docs = render({'certs.enabled': False, 'secrets.enabled': False},
                      unset=['certs.public.acme.email', 'certs.public.route53.hostedZoneID',
                             'global.environment', 'global.region'])
        kinds = {d['kind'] for d in docs}
        self.assertFalse(kinds & {'Certificate', 'Issuer', 'ClusterIssuer', 'ExternalSecret', 'SecretStore'}, kinds)


@unittest.skipUnless(HELM, 'no helm (set HELM_BIN, or REQUIRE_HELM=1 to fail)')
class ExternalSecrets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render()

    def secrets(self, docs=None):
        out = {}
        for name, es in by_kind(docs or self.docs, 'ExternalSecret').items():
            spec = es['spec']
            self.assertEqual(spec['secretStoreRef'], {'kind': 'SecretStore', 'name': 'intentd-aws'})
            self.assertEqual(spec['target']['name'], name)
            remotes = {d['remoteRef']['key'] for d in spec['data']}
            self.assertEqual(len(remotes), 1, name)
            out[name] = (remotes.pop(), {d['secretKey'] for d in spec['data']}, spec)
        return out

    def test_the_contract_secrets_and_keys(self):
        got = self.secrets()
        self.assertEqual(set(got), set(EXTERNAL_SECRETS))
        for name, (remote, keys) in EXTERNAL_SECRETS.items():
            self.assertEqual(got[name][0], f'intent/staging/{remote}', name)
            self.assertEqual(got[name][1], keys, name)
        self.assertEqual(got['intentd-internal-ca'][2]['target']['template'], {'type': 'kubernetes.io/tls'})

    def test_every_remote_secret_exists_in_terraform(self):
        docs = render({'secrets.ghcrPull.enabled': True})
        remotes = {v[0].removeprefix('intent/staging/') for v in self.secrets(docs).values()}
        self.assertEqual(remotes - terraform_secret_names(), set())
        self.assertEqual(terraform_secret_names() - remotes, set(),
                         'a Terraform secret no ExternalSecret reads')

    def test_properties_have_no_dots(self):
        # External Secrets reads a dot in a property as a JSON path separator.
        for es in by_kind(self.docs, 'ExternalSecret').values():
            for d in es['spec']['data']:
                self.assertNotIn('.', d['remoteRef'].get('property', ''), es['metadata']['name'])

    def test_store_uses_the_stack_region_and_ambient_credentials(self):
        store = by_kind(self.docs, 'SecretStore')['intentd-aws']
        self.assertEqual(store['spec'], {'provider': {'aws': {'service': 'SecretsManager', 'region': 'us-east-2'}}})
        self.assertEqual(store['metadata']['annotations']['helm.sh/hook-weight'], '-20')

    def test_the_migrate_jobs_secrets_exist_before_the_jobs(self):
        docs = render({'secrets.ghcrPull.enabled': True})
        jobs = [d for d in docs if d['kind'] == 'Job']
        self.assertTrue(jobs)
        job_weight = {int(j['metadata']['annotations']['helm.sh/hook-weight']) for j in jobs}
        self.assertEqual(job_weight, {0})
        needed = set()
        for job in jobs:
            self.assertIn('pre-install', job['metadata']['annotations']['helm.sh/hook'])
            pod = job['spec']['template']['spec']
            needed |= {p['name'] for p in pod.get('imagePullSecrets', [])}
            for c in pod.get('containers', []) + pod.get('initContainers', []):
                for e in c.get('env', []):
                    ref = e.get('valueFrom', {}).get('secretKeyRef')
                    if ref:
                        needed.add(ref['name'])
                for f in c.get('envFrom', []):
                    if 'secretRef' in f:
                        needed.add(f['secretRef']['name'])
            for v in pod.get('volumes', []):
                if 'secret' in v:
                    needed.add(v['secret']['secretName'])
        hooked = {}
        for name, es in by_kind(docs, 'ExternalSecret').items():
            ann = es['metadata'].get('annotations', {})
            if 'helm.sh/hook' in ann:
                hooked[name] = es
                self.assertEqual(ann['helm.sh/hook'], 'pre-install,pre-upgrade')
                self.assertLess(int(ann['helm.sh/hook-weight']), 0)
                self.assertEqual(ann['helm.sh/hook-delete-policy'], 'before-hook-creation')
                # Recreating the hook must not delete the Secret pods read.
                self.assertEqual(es['spec']['target']['creationPolicy'], 'Orphan')
            else:
                self.assertEqual(es['spec']['target']['creationPolicy'], 'Owner', name)
        self.assertLessEqual(needed - {'intentd-ghcr-pull'}, set(hooked), 'a migrate Job reads a Secret created after it')
        self.assertEqual(set(hooked), {'intentd-neki-direct', 'intentd-accounts-db-direct', 'intentd-ghcr-pull'})

    def test_prefix(self):
        docs = render({'secrets.prefix': 'intent/blue/'})
        for remote, _, _ in self.secrets(docs).values():
            self.assertTrue(remote.startswith('intent/blue/'), remote)

    def test_ghcr_pull_secret_is_optional(self):
        docs = render({'secrets.ghcrPull.enabled': True})
        _, keys, spec = self.secrets(docs)['intentd-ghcr-pull']
        self.assertEqual(keys, {'.dockerconfigjson'})
        self.assertEqual(spec['target']['template'], {'type': 'kubernetes.io/dockerconfigjson'})

    def test_oauth_providers(self):
        docs = render({'secrets.oauthProviders': ['github']})
        self.assertEqual(self.secrets(docs)['intentd-accounts-oauth'][1],
                         {'INTENTD_ACCOUNTS_GITHUB_CLIENT_ID', 'INTENTD_ACCOUNTS_GITHUB_CLIENT_SECRET'})
        for bad, message in [(['gitlab'], 'unknown provider'), (None, 'at least one'), ([], 'at least one')]:
            with self.subTest(bad=bad), self.assertRaises(RenderError) as err:
                render({'secrets.oauthProviders': bad})
            self.assertIn(message, str(err.exception))


class RoleTestScript(unittest.TestCase):
    """files/role-test.sh against a curl stub that plays the cluster."""

    # (cert dir, path) -> status the stub prints; anything else prints 000.
    HEALTHY = {
        ('router', '/internal/v1/jwks'): '200',
        ('router', '/ws'): '426',
        ('server', '/internal/forward'): '400',
        ('router', '/internal/forward'): '403',
        ('server', '/ws'): '403',
        ('router', '/internal/v1/tenants/role-test/members'): '403',
    }

    def run_script(self, table):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / 'curl'
            stub.write_text(f'''#!/usr/bin/env python3
import json, sys, urllib.parse
table = {{tuple(k.split("|")): v for k, v in json.loads({json.dumps(json.dumps({"|".join(k): v for k, v in table.items()}))}).items()}}
args = sys.argv[1:]
cert = args[args.index("--cert") + 1].split("/")[2]
path = urllib.parse.urlparse(args[-1]).path
code = table.get((cert, path), "000")
sys.stdout.write(code)
sys.exit(0 if code != "000" else 35)
''')
            stub.chmod(0o755)
            env = dict(os.environ, PATH=f'{tmp}:{os.environ["PATH"]}', SERVER_ADDR='intentd-role-test-server.intent.svc:5192',
                       SERVER_NAME='intentd-server.internal', SERVER_PORT='5192', ACCOUNTS_URL='https://intentd-accounts-internal.intent.svc:8443')
            return subprocess.run(['/bin/sh', str(ROLE_TEST)], env=env, capture_output=True, text=True, check=False)

    def test_a_healthy_cluster_passes(self):
        out = self.run_script(self.HEALTHY)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn('all role checks passed', out.stdout)
        self.assertNotIn('FAIL', out.stdout)

    def test_each_failure_is_caught(self):
        cases = {
            'server admits a no-role cert': {('norole', '/ws'): '200'},
            'accounts admits an unknown role': {('unknown', '/internal/v1/jwks'): '200'},
            'router may forward': {('router', '/internal/forward'): '200'},
            'router reads tenant members': {('router', '/internal/v1/tenants/role-test/members'): '200'},
            'server down': {('router', '/ws'): '000', ('server', '/internal/forward'): '000'},
            'accounts down': {('router', '/internal/v1/jwks'): '000'},
        }
        for name, change in cases.items():
            with self.subTest(name):
                out = self.run_script({**self.HEALTHY, **change})
                self.assertEqual(out.returncode, 1, out.stdout)
                self.assertIn('FAIL', out.stdout)

    def test_the_server_is_reached_by_its_certificate_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'args'
            stub = Path(tmp) / 'curl'
            stub.write_text(f'#!/bin/sh\necho "$@" >> {log}\nprintf 000\nexit 35\n')
            stub.chmod(0o755)
            env = dict(os.environ, PATH=f'{tmp}:{os.environ["PATH"]}', SERVER_ADDR='svc.ns.svc:5192',
                       SERVER_NAME='intentd-server.internal', SERVER_PORT='5192', ACCOUNTS_URL='https://a:8443')
            subprocess.run(['/bin/sh', str(ROLE_TEST)], env=env, capture_output=True, check=False)
            calls = log.read_text().splitlines()
        server_calls = [c for c in calls if 'intentd-server.internal' in c]
        self.assertTrue(server_calls)
        for call in server_calls:
            self.assertIn('--connect-to intentd-server.internal:5192:svc.ns.svc:5192', call)
            self.assertIn('--cacert /certs/router/ca.crt', call)


if __name__ == '__main__':
    unittest.main()
