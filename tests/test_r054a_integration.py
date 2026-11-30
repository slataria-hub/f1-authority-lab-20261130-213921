"""Real local Git object/release integration; fixture signatures only, never a remote deploy.
Uses existing trusted repository's automatic-release fixture. Run on full checkout.
"""
import json,os,tempfile,unittest,sys
from pathlib import Path
from unittest.mock import patch
import test_automatic_release as fixture
import auto_release as a
import r054a_generation as g
from release_store import canon
from static_build import sha

class GenerationIntegration(unittest.TestCase):
    def setUp(self):
        self.f=fixture.AutoTests('test_auto_release_and_two_builds');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.repo=self.f.repo;self.store=self.f.s;self.old=self.f.code;self.oldpin=self.f.pin;self.oldpol=self.f.pol
        # Create a new code commit that is a real descendant; change only the allowed app asset.
        file=self.repo/'web/preview/app.mjs';file.write_bytes(file.read_bytes()+b'\n// public interface candidate fixture\n')
        self.store.git('add','web/preview/app.mjs');tree=self.store.git('write-tree').decode().strip()
        self.code=self.store.git('commit-tree',tree,'-p',self.old,data=b'new generation fixture\n').decode().strip();self.store.git('update-ref','refs/remotes/origin/main',self.code)
        self.pol={'version':2,'basePolicy':self.oldpol};self.pin='9'*64
        self.out=self.f.root/'candidate';self.out.mkdir()
    def code_candidate(self):
        env={'GITHUB_EVENT_NAME':'workflow_dispatch','F1_R054A_PUBLISH_CODE':'true','F1_R054A_CODE_RELEASE':'true','GITHUB_RUN_ID':'2','GITHUB_RUN_ATTEMPT':'1'}
        with patch.dict(os.environ,env),patch.object(a,'check'):
            report,d=g.prepare_code(self.store,self.out,self.pol,self.pin,self.code,'a'*40,self.f.state)
        self.assertEqual(report['status'],'CODE_CANDIDATE')
        files={n:(self.out/n).read_bytes() for n in a.AUTO_FILES};c=self.f.commit('f1-releases',files,self.f.oldrelease)
        return c,d,files
    def test_code_release_immutable_data_and_old_rollback(self):
        c,d,files=self.code_candidate();ap=files['auto-approval.json']
        def verify(raw,code):
            self.assertEqual(raw,ap);self.assertEqual(code,self.code)
        with patch.object(a,'attest',side_effect=verify):
            site,desc=a.automatic_files(self.repo,c,self.pol,self.pin,self.code,expected_baseline=self.f.seed,expected_run=('2','1'),expected_state='a'*40)
            old,od=a.resolve_entry(self.repo,self.f.seed,self.pol,self.pin,self.code)
        self.assertEqual(desc,d);self.assertEqual(site['official.json'],old['official.json']);self.assertEqual(site['visual-media.json'],old['visual-media.json']);self.assertNotEqual(site['app.mjs'],old['app.mjs']);self.assertEqual(d['dataCommit'],od['dataCommit'])
        a.stage_site(self.f.root/'new-site',site);a.stage_site(self.f.root/'rollback-site',old)
        self.assertEqual((self.f.root/'rollback-site/official.json').read_bytes(),(self.f.root/'new-site/official.json').read_bytes())
    def test_code_release_rejects_bad_signature_and_replay(self):
        c,d,files=self.code_candidate()
        with patch.object(a,'attest',side_effect=ValueError('wrong signer')),self.assertRaisesRegex(ValueError,'wrong signer'):a.automatic_files(self.repo,c,self.pol,self.pin,self.code)
        with patch.object(a,'attest'),self.assertRaises(ValueError):a.automatic_files(self.repo,c,self.pol,self.pin,self.code,expected_run=('999','1'))
    def test_old_automatic_generation_resolves_with_old_signer_only(self):
        # Build an actual V1 sporting release from old fixture. Its previous seed remains manual.
        c,d=self.f.candidate();raw=self.f.ap
        with patch.object(g,'OLD_CODE',self.old),patch.object(g,'OLD_PIN',self.oldpin),patch.object(g,'old_policy',return_value=self.oldpol),patch.object(a,'attest',side_effect=lambda b,co:self.assertEqual((b,co),(raw,self.old))):
            site,got=a.automatic_files(self.repo,c,self.pol,self.pin,self.code);self.assertEqual(got,d)
            with self.assertRaises(ValueError):a.automatic_files(self.repo,c,self.pol,self.pin,self.code,expected_run=('2','1'))
        self.assertTrue(site['official.json'])
if __name__=='__main__':unittest.main()
