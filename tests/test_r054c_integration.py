"""Local Git integration with real release/rights fixtures; signature transport mocked, never deploys."""
import os,copy,json,unittest
from unittest.mock import patch
import test_automatic_release as fixture
import auto_release as a
import r054a_generation as g
import r054c_continuity as c
from release_store import canon
from static_build import sha

class ManualAndRollback(unittest.TestCase):
    def setUp(self):
        self.f=fixture.AutoTests('test_auto_release_and_two_builds');self.f.setUp();self.addCleanup(self.f.doCleanups);self.repo=self.f.repo;self.store=self.f.s
        oldcode=self.f.code;app=self.repo/'web/preview/app.mjs';app.write_bytes(app.read_bytes()+b'\n// CLOUD02C candidate fixture\n');self.store.git('add','web/preview/app.mjs');tree=self.store.git('write-tree').decode().strip();self.code=self.store.git('commit-tree',tree,'-p',oldcode,data=b'new code fixture\n').decode().strip();self.store.git('update-ref','refs/remotes/origin/main',self.code)
        self.pol={'version':2,'basePolicy':self.f.pol,'manualAdmission':'owner_pinned_A_B_only','ownerRollback':'exact_previous_attested'};self.pin='9'*64
        old=copy.deepcopy(self.f.state);oldhead=self.f.commit(a.STATE,{'state.json':canon(old)});self.prior=dict(old,policySha256=self.pin,trustedCommit=self.code,parent=oldhead,event='migrated');self.head=self.f.commit(a.STATE,{'state.json':canon(self.prior)},oldhead)
        # Prepare independent synthetic data/media with existing fixture. Build manual descriptor using active code.
        previous_auto,desc=self.f.candidate();d=a.p.describe(self.repo,code_commit=self.code,data_commit=desc['dataCommit'],source_data_commit=desc['sourceDataCommit'],media_commit=desc['mediaCommit'],formed_at=fixture.AT)
        self.desc,self.ap=a.p.finalize(d,d['releaseId'],'fixture owner','fixture architect','independent fixture',fixture.AT);self.manual=self.f.commit('f1-releases',{'release.json':canon(self.desc),'approval.json':self.ap},previous_auto)
    def attempt(self,prior,head,run):
        s=a.transition(prior,head,'attempt',run,fixture.AT);return self.f.commit(a.STATE,{'state.json':canon(s)},head),s
    def operation(self,kind,prior,head,release_parent,run):
        if kind==c.MANUAL:
            _,old=a.resolve_entry(self.repo,prior['current'],self.pol,self.pin,self.code);_,details=c.manual_details(self.repo,old,self.manual,sha(self.ap),self.code)
        else:_,details=c.rollback_details(self.repo,prior,self.pol,self.pin,self.code)
        doc=c.make_intent(kind,head,canon(prior),prior,self.pin,self.code,details);env={'GITHUB_EVENT_NAME':'workflow_dispatch','F1_AUTO_ENABLED':'false','F1_R054C_OWNER_INTENT_SHA256':sha(canon(doc)),'GITHUB_RUN_ID':run,'GITHUB_RUN_ATTEMPT':'1','F1_R054C_MANUAL_COMMIT':self.manual if kind==c.MANUAL else '', 'F1_R054C_ROLLBACK':'true' if kind==c.ROLLBACK else 'false','F1_R054A_PUBLISH_CODE':'false','F1_APPROVAL_SHA256':sha(self.ap)}
        with patch.dict(os.environ,env):
            c.preflight(self.store,self.pol,self.pin,self.code,head,prior);h,s=self.attempt(prior,head,run)
            out=self.f.root/('owner-'+run);out.mkdir();report,d=c.prepare(self.store,out,self.pol,self.pin,self.code,h,s)
            commit=self.f.commit('f1-releases',{n:(out/n).read_bytes() for n in a.AUTO_FILES},release_parent)
            checked=a.transition(s,h,'checked',run,fixture.AT,status=report['status']);ch=self.f.commit(a.STATE,{'state.json':canon(checked)},h)
            kw=dict(expected_baseline=s['current'],expected_run=(run,'1'),expected_state=h)
            files,got=a.automatic_files(self.repo,commit,self.pol,self.pin,self.code,**kw);self.assertEqual(d,got)
            with self.assertRaises(ValueError):a.automatic_files(self.repo,commit,self.pol,self.pin,self.code,**dict(kw,expected_run=('999','1')))
            with patch.dict(os.environ,{'F1_R054C_OWNER_INTENT_SHA256':'0'*64}),self.assertRaises(ValueError):a.automatic_files(self.repo,commit,self.pol,self.pin,self.code,**kw)
            entry=c.published_entry(self.repo,commit,files,d,self.pol,self.pin,self.code,checked,run,fixture.AT,fixture.AT);state=a.transition(checked,ch,'reverted' if kind==c.ROLLBACK else 'published',run,fixture.AT,entry=entry);g.validate_append(checked,ch,state)
            sh=self.f.commit(a.STATE,{'state.json':canon(state)},ch);return commit,files,sh,state
    def test_manual_acceptance_continuity_and_exact_rollback(self):
        with patch.object(a,'attest'),patch.object(a,'check'):
            oldfiles,_=a.resolve_entry(self.repo,self.prior['current'],self.pol,self.pin,self.code)
            wrapper,site,head,state=self.operation(c.MANUAL,self.prior,self.head,self.manual,'2');self.assertEqual(state['current']['approvalType'],'manual');self.assertEqual(state['previous'],self.prior['current']);self.assertEqual(state['lastSuccessfulCheck'],self.prior['lastSuccessfulCheck']);self.assertEqual(a.resolve_entry(self.repo,state['current'],self.pol,self.pin,self.code)[0],site)
            # Exact new baseline used by following automatic preparation, not legacy seed.
            self.assertEqual(a.baseline(self.store,self.pol,self.pin,self.code,state)[1],self.desc['sourceDataCommit'])
            rollback,restored,rh,rs=self.operation(c.ROLLBACK,state,head,wrapper,'3');self.assertEqual(restored,oldfiles);self.assertTrue(c.same_entry(rs['current'],self.prior['current']));self.assertTrue(c.same_entry(rs['previous'],state['current']));self.assertEqual(a.resolve_entry(self.repo,rs['current'],self.pol,self.pin,self.code)[0],oldfiles)
            with self.assertRaises(ValueError):a.automatic_files(self.repo,rollback,self.pol,self.pin,self.code) # authorization wrapper not a release pointer
if __name__=='__main__':unittest.main()
