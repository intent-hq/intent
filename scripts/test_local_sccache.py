#!/usr/bin/env python3
"""Local make build opts into the configured compiler cache without changing wrappers."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from make_fixture_env import fixture_env  # noqa: E402

class LocalCache(unittest.TestCase):
    def run_build(self, configured=False, binary=True, wrapper=None, disabled=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'Cargo.toml').write_text('')
            for name, script in {
                'cargo': '#!/bin/sh\nprintf "wrapper=%s\\nendpoint=%s\\n" "$RUSTC_WRAPPER" "$SCCACHE_WEBDAV_ENDPOINT"\n',
                'bash': '#!/bin/sh\nexec /bin/bash "$@"\n',
                'python3': f'#!/bin/sh\nexec "{sys.executable}" "$@"\n',
                **({'sccache': '#!/bin/sh\nexit 0\n'} if binary else {}),
            }.items():
                p=root/name;p.write_text(script);p.chmod(0o755)
            env=fixture_env(PATH=temp,XDG_CACHE_HOME=str(root/'cache'))
            if configured:env.update(SCCACHE_WEBDAV_ENDPOINT='https://cache.example.com',SCCACHE_WEBDAV_TOKEN='fixture-secret')
            if wrapper is not None:env['RUSTC_WRAPPER']=wrapper
            if disabled:env['INTENT_SCCACHE_DISABLED']='1'
            # Use the real recipe with the preflight overridden by a test-only makefile.
            fixture=root/'fixture.mk';fixture.write_text(f'include {ROOT}/Makefile\nensure-intentd-submodule: ;\n')
            result=subprocess.run(['/usr/bin/make','-s','-f',str(fixture),'build',f'INTENTD_DIR={root}',f'PATH={temp}'],env=env,cwd=ROOT,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('fixture-secret',result.stdout+result.stderr)
            return result.stdout

    def test_configured(self):self.assertIn('wrapper=sccache',self.run_build(configured=True))
    def test_unconfigured(self):self.assertIn('wrapper=\n',self.run_build())
    def test_missing_tool(self):self.assertIn('wrapper=\n',self.run_build(configured=True,binary=False))
    def test_explicit_wrapper(self):self.assertIn('wrapper=custom',self.run_build(configured=True,wrapper='custom'))
    def test_explicit_disabled_wrapper(self):self.assertIn('wrapper=\n',self.run_build(configured=True,wrapper=''))
    # setup-sccache.py leaves the WebDAV values but no RUSTC_WRAPPER when the
    # job's server cannot start; re-wrapping would hit sccache's 10 s startup
    # timeout again (intent-hq/intent#8802), so its marker keeps the build uncached.
    def test_ci_fallback_marker(self):self.assertIn('wrapper=\n',self.run_build(configured=True,disabled=True))

if __name__=='__main__':unittest.main()
