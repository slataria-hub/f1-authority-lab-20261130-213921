"""Unit tests for public-only scheduling, migration and release authority.
Signature transport is mocked here. Actual GH verification is mandatory in production.
"""
import copy,json,os,sys,unittest,hashlib
from pathlib import Path
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
from unittest.mock import Mock,MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import r054a_schedule as schedule
import r054a_generation as g
import r054a_gate as gate

AT='2026-11-30T00:00:00+00:00';NOW=datetime.fromisoformat(AT);HEAD='1'*40;PARENT='2'*40;CODE='3'*40;PIN='4'*64

def canon(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
def state():return dict(version=1,policySha256=g.OLD_PIN,trustedCommit=g.OLD_CODE,parent=PARENT,lastAttempt={'at':AT,'status':'NO_CHANGE','runId':'12'},lastSuccessfulCheck=AT,current={'releaseCommit':'5'*40,'releaseId':'6'*64,'approvalSha256':'7'*64},previous=None,event='checked',runId='12',at=AT)
class ScheduleTests(unittest.TestCase):
    def test_intervals(self):
        for d,expected in [('2026-11-29',30),('2026-11-30',15),('2026-12-03',15),('2026-12-04',360),('2027-02-01',1440)]:
            self.assertEqual(schedule.interval(NOW,[{'date':d,'status':'scheduled'}],schedule.DEFAULT),expected)
    def test_cancelled_and_new_season(self):
        self.assertEqual(schedule.interval(NOW,[{'date':'2026-11-30','status':'cancelled'}],schedule.DEFAULT),1440)
        now=datetime(2028,3,1,tzinfo=timezone.utc);self.assertEqual(schedule.interval(now,[{'date':'2028-03-03','status':'scheduled'}],schedule.DEFAULT),15)
    def test_due(self):
        e=[{'date':'2026-11-30','status':'scheduled'}]
        self.assertFalse(schedule.due(NOW-timedelta(minutes=14),NOW,e,schedule.DEFAULT))
        self.assertTrue(schedule.due(NOW-timedelta(minutes=15),NOW,e,schedule.DEFAULT))
        self.assertTrue(schedule.due(NOW,NOW,e,schedule.DEFAULT,True))
        self.assertTrue(schedule.due(None,NOW,e,schedule.DEFAULT))
    def test_invalid_config_and_future(self):
        with self.assertRaises(ValueError):schedule.config(dict(schedule.DEFAULT,weekend=0))
        with self.assertRaises(ValueError):schedule.due(NOW+timedelta(seconds=1),NOW,[],schedule.DEFAULT)
    def test_gate_canonical_identical(self):self.assertEqual(gate.canon({'b':1,'a':'тест'}),canon({'b':1,'a':'тест'}))

class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.a=SimpleNamespace(canon=canon,parse_json=json.loads,p=SimpleNamespace(validate_time=lambda t:datetime.fromisoformat(t),tree_files=Mock(),reachable=Mock(),commit_id=lambda x:g.hexid(x,40)),state_value=Mock(side_effect=lambda s,p,c:s if s['policySha256']==p and s['trustedCommit']==c else (_ for _ in ()).throw(ValueError('pins'))),policy_value=Mock(),attest=Mock(),resolve_entry=Mock(),remote_head=Mock(return_value=HEAD),STATE='f1-publication-state',check=Mock(),write_state=Mock(),stamp=lambda:AT,make_commit=Mock(return_value='8'*40),push_commits=Mock(),AUTO_FILES={'release.json','auto-approval.json','review.json'})
        self.patch=patch.object(g,'core',return_value=self.a);self.patch.start();self.addCleanup(self.patch.stop)
    def test_owner_intent_pinned(self):
        raw=canon(state());doc=g.intent(HEAD,raw,CODE,PIN);env={'F1_R054A_OLD_STATE':HEAD,'F1_R054A_MIGRATION_SHA256':g.sha(canon(doc))}
        self.assertEqual(g.owner_intent(HEAD,raw,CODE,PIN,env),doc)
        for h,b,c,p in [(PARENT,raw,CODE,PIN),(HEAD,raw+b' ',CODE,PIN),(HEAD,raw,'9'*40,PIN),(HEAD,raw,CODE,'9'*64)]:
            with self.assertRaises(ValueError):g.owner_intent(h,b,c,p,env)
    def test_policy_version_and_old_pin(self):
        pol={'version':2,'previous':{'trustedCommit':g.OLD_CODE,'policySha256':g.OLD_PIN},'intervalMinutes':schedule.DEFAULT,'basePolicy':{'version':1},'codeOnly':'owner_dispatch_app_only','manualAdmission':'owner_pinned_A_B_only','ownerRollback':'exact_previous_attested','interruptedRecovery':'owner_pinned_exact_current_attested'};raw=canon(pol);old=Mock()
        self.assertEqual(g.validate_policy(raw,g.sha(raw),CODE,old),pol);old.assert_called_once()
        with self.assertRaises(ValueError):g.validate_policy(raw,PIN,CODE,old)
        pol['previous']['trustedCommit']=CODE;raw=canon(pol)
        with self.assertRaises(ValueError):g.validate_policy(raw,g.sha(raw),CODE,old)
    def test_migration_preserves_history(self):
        old=state();new=g.migrated_state(old,HEAD,PIN,CODE,'13',AT);self.assertEqual(g.validate_migrated(old,HEAD,new,PIN,CODE),new)
        for field,val in [('parent',PARENT),('current',{}),('previous',{}),('lastSuccessfulCheck',None),('lastAttempt',None),('trustedCommit',g.OLD_CODE),('event','checked')]:
            with self.subTest(field=field),self.assertRaises(ValueError):g.validate_migrated(old,HEAD,dict(new,**{field:val}),PIN,CODE)
    def test_migration_context(self):
        with patch.dict(os.environ,{'GITHUB_EVENT_NAME':'workflow_dispatch','F1_R054A_MIGRATE':'true','F1_AUTO_ENABLED':'false'},clear=True):
            g.migration_context({'version':2})
            with patch.dict(os.environ,{'F1_AUTO_ENABLED':'true'}),self.assertRaises(ValueError):g.migration_context({'version':2})
    def test_state_signature_required(self):
        self.a.attest.side_effect=ValueError('bad old signature');self.a.p.tree_files.return_value={'state.json':canon(state())}
        with patch.object(g,'old_policy',return_value={}),patch.object(g,'owner_intent'),self.assertRaisesRegex(ValueError,'bad old signature'):g.old_state(Mock(),{},PIN,CODE,HEAD)
        self.a.resolve_entry.assert_not_called()
    def test_lineage_exact_anchor(self):
        old=state();new=g.migrated_state(old,HEAD,PIN,CODE,'13',AT);m='8'*40;store=Mock();store.repo=Path('.');store.git.side_effect=[(m+'\n').encode(),(m+' '+HEAD+'\n').encode()];self.a.p.tree_files.return_value={'state.json':canon(new)}
        with patch.dict(os.environ,{'F1_R054A_OLD_STATE':HEAD}),patch.object(g,'old_state',return_value=(canon(old),old)):
            self.assertEqual(g.verify_lineage(store,m,{'version':2},PIN,CODE),m)
            with self.assertRaises(ValueError):g.verify_lineage(store,HEAD,{'version':2},PIN,CODE)
        self.a.attest.assert_called_with(canon(new),CODE)
    def test_wrong_new_signature_prevents_append(self):
        old=state();self.a.attest.side_effect=ValueError('bad new signature');out=MagicMock();(out/'state.json').read_bytes.return_value=canon(g.migrated_state(old,HEAD,PIN,CODE,'13',AT))
        # pathlib path is used in real CLI; mock old state transport only.
        with patch.object(g,'migration_context'),patch.object(g,'old_state',return_value=(canon(old),old)),self.assertRaises(ValueError):g.migration_commit(Mock(),out,{'version':2},PIN,CODE)
        self.a.push_commits.assert_not_called()
    def test_release_generation_route(self):
        self.a.p.tree_files.return_value={'auto-approval.json':canon({'trustedCommit':g.OLD_CODE,'policySha256':g.OLD_PIN})};pol={'version':2}
        with patch.object(g,'old_policy',return_value={'version':1}),patch.object(g.core(),'Store',create=True):
            self.assertEqual(g.authority(Path('.'),HEAD,pol,PIN,CODE)[:3],({'version':1},g.OLD_PIN,g.OLD_CODE))
        with self.assertRaises(ValueError):g.authority(Path('.'),HEAD,{'version':1},PIN,CODE)
        self.a.p.tree_files.return_value={'auto-approval.json':canon({'trustedCommit':'9'*40,'policySha256':PIN})}
        with self.assertRaises(ValueError):g.authority(Path('.'),HEAD,pol,PIN,CODE)
    def test_code_only_delta(self):
        old={k:'x' for k in g.SAME};old.update(codeCommit='a'*40,fileManifest={'app.mjs':{'sha256':'1'},'official.json':{'sha256':'2'},'media.mjs':{'sha256':'3'}})
        new=copy.deepcopy(old);new['codeCommit']=CODE;new['fileManifest']['app.mjs']['sha256']='4';g.assert_code_delta(old,new)
        for field in g.SAME:
            with self.subTest(field=field),self.assertRaises(ValueError):g.assert_code_delta(old,dict(new,**{field:'tampered'}))
        bad=copy.deepcopy(new);bad['fileManifest']['media.mjs']['sha256']='bad'
        with self.assertRaises(ValueError):g.assert_code_delta(old,bad)
    def test_code_only_requires_owner_switch(self):
        with patch.dict(os.environ,{'GITHUB_EVENT_NAME':'workflow_dispatch','F1_R054A_PUBLISH_CODE':'true','F1_R054A_CODE_RELEASE':'false'},clear=True),self.assertRaises(ValueError):g.prepare_code(Mock(),Mock(),{'version':2},PIN,CODE,HEAD,state())
        self.a.resolve_entry.assert_not_called()
    def test_release_ancestor(self):
        with self.assertRaises(ValueError):g.verify_ancestor(Path('.'),HEAD,HEAD)
        g.verify_ancestor(Path('.'),PARENT,HEAD);self.a.p.reachable.assert_called_once_with(Path('.'),PARENT,HEAD)

if __name__=='__main__':unittest.main()
