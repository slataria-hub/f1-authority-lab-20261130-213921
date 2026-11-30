"""Focused regressions, synthetic values and mocked signature transport."""
import copy,json,sys,unittest,os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import r054c_continuity as c
import r054a_generation as g
import cloud02_verifier as cv
from test_cloud02_verifier import fixture,jol

def canon(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
class CrosswalkTests(unittest.TestCase):
    def team(self,ext,canonical,name,observed):
        a,b=fixture();b['constructors'][0].update(id=canonical,name=name);b['events'][0]['sessions'][0]['results'][0]['constructorId']=canonical
        return cv.Crosswalk(b,b),jol(Constructor={'constructorId':ext,'name':observed})
    def test_alpine(self):
        cw,row=self.team('alpine','f1db:alpine','Alpine','Alpine F1 Team');self.assertEqual(cw.team(row,2026,'f1db:kimi-antonelli'),'f1db:alpine')
    def test_cadillac(self):
        cw,row=self.team('cadillac','f1db:cadillac','Cadillac','Cadillac Formula 1 Team');self.assertEqual(cw.team(row,2026,'f1db:kimi-antonelli'),'f1db:cadillac')
    def test_periods(self):
        self.assertIsNotNone(cv.team_rule('rb',2025));self.assertIsNotNone(cv.team_rule('rb',2026));self.assertIsNone(cv.team_rule('rb',2024));self.assertIsNone(cv.team_rule('cadillac',2027))
    def test_overlapping_period_rejected(self):
        with patch.dict(cv.TEAM_ALIASES,{'rb':[(2025,2026,'a',set()),(2026,2027,'b',set())]}),self.assertRaisesRegex(cv.ReviewError,'TEAM_CROSSWALK_AMBIGUOUS'):cv.team_rule('rb',2026)
    def test_alias_collision_rejected(self):
        cw,row=self.team('alpine','f1db:alpine','Alpine','Alpine F1 Team');cw.teams.append({'id':'f1db:other','name':'Alpine F1 Team','aliases':[]});cw.season_teams[2026].add('f1db:other')
        with self.assertRaisesRegex(cv.ReviewError,'TEAM_ALIAS_CONFLICT'):cw.team(row,2026,'f1db:kimi-antonelli')
    def test_lapped(self):
        a,b=fixture();e=b['events'][0];s=e['sessions'][0];z=s['results'][0];z.update(position=2,positionText='2',classified=True,status='finished',rawStatus='2',laps=9)
        other=copy.deepcopy(b['drivers'][0]);other.update(id='f1db:other',givenName='Other',familyName='Driver');b['drivers'].append(other)
        s['results'].append(dict(z,driverId=other['id'],position=1,positionText='1',rawStatus='1',laps=10))
        r=jol(position='2',positionText='2',status='Lapped',laps='9');w=jol(Driver={'driverId':'other','givenName':'Other','familyName':'Driver','dateOfBirth':'2006-08-25'},position='1',positionText='1',status='Finished',laps='10');f=[]
        self.assertEqual(cv.compare_session(e,s,[r,w],cv.Crosswalk(a,b),f),2)
        r['laps']='10';f=[]
        with self.assertRaises(cv.ReviewError):cv.compare_session(e,s,[r,w],cv.Crosswalk(a,b),f)
        self.assertIn('FIELD_MISMATCH',[x['code'] for x in f]);self.assertIn('FIELD_UNCONFIRMED',[x['code'] for x in f])
    def test_summary_dedup(self):
        e={'status':'BLOCKED','checks':[{'target':'q','status':'BLOCKED','code':'TEAM_CROSSWALK_MISSING'},{'target':'r','status':'BLOCKED','code':'SOURCE_UNAVAILABLE'}],'fieldFindings':[{'target':'q','entity':'a','code':'TEAM_CROSSWALK_MISSING'},{'target':'q','entity':'b','code':'TEAM_CROSSWALK_MISSING'}]};s=cv.safe_summary(e);self.assertEqual(s['codes'],{'TEAM_CROSSWALK_MISSING':2,'SOURCE_UNAVAILABLE':1});self.assertEqual(s['blockedCheckCodes']['TEAM_CROSSWALK_MISSING'],1)
class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.core=SimpleNamespace(canon=canon);self.p=patch.object(g,'core',return_value=self.core);self.p.start();self.addCleanup(self.p.stop)
        self.entry={'releaseCommit':'a'*40,'releaseId':'b'*64,'approvalType':'manual','approvalSha256':'c'*64,'runId':'1'};self.state={'current':self.entry};self.head='d'*40;self.pin='e'*64;self.code='f'*40
    def test_owner_intent_exact(self):
        d=c.make_intent(c.MANUAL,self.head,b'old',self.state,self.pin,self.code,{'manualCommit':'1'*40});env={'GITHUB_EVENT_NAME':'workflow_dispatch','F1_AUTO_ENABLED':'false','F1_R054C_OWNER_INTENT_SHA256':c.sha(canon(d))};c.require_owner(d,env)
        for k,v in [('priorStateCommit','2'*40),('priorStateSha256','3'*64),('trustedCommit','4'*40),('policySha256','5'*64),('details',{})]:
            with self.subTest(k=k),self.assertRaises(ValueError):c.require_owner(dict(d,**{k:v}),env)
    def test_owner_requires_paused_dispatch(self):
        d=c.make_intent(c.ROLLBACK,self.head,b'old',self.state,self.pin,self.code,{'target':self.entry});env={'GITHUB_EVENT_NAME':'workflow_dispatch','F1_AUTO_ENABLED':'true','F1_R054C_OWNER_INTENT_SHA256':c.sha(canon(d))}
        with self.assertRaises(ValueError):c.require_owner(d,env)
        with self.assertRaises(ValueError):c.require_owner(d,dict(env,F1_AUTO_ENABLED='false',GITHUB_EVENT_NAME='schedule'))
    def test_modes(self):
        self.assertEqual(c.mode({'F1_R054C_ROLLBACK':'true'}),c.ROLLBACK);self.assertEqual(c.mode({'F1_R054C_MANUAL_COMMIT':'1'*40}),c.MANUAL)
        for e in ({'F1_R054C_ROLLBACK':'true','F1_R054C_MANUAL_COMMIT':'1'*40},{'F1_R054C_ROLLBACK':'true','F1_R054A_PUBLISH_CODE':'true'}):
            with self.assertRaises(ValueError):c.mode(e)
    def test_seed_after_rollback(self):
        newer=dict(self.entry,runId='2');self.assertTrue(c.is_seed({'version':2,'basePolicy':{'seed':self.entry}},newer));self.assertFalse(c.is_seed({'version':1,'seed':self.entry},newer));self.assertFalse(c.is_seed({'version':2,'basePolicy':{'seed':self.entry}},dict(newer,approvalSha256='0'*64)))
    def test_missing_previous(self):
        with self.assertRaises(ValueError):c.rollback_details(Path('.'),self.state,{},self.pin,self.code)
    def test_read_state_wrong_signature(self):
        self.core.p=SimpleNamespace(reachable=Mock(),tree_files=Mock(return_value={'state.json':b'{}'}));self.core.STATE='f1-publication-state';self.core.attest=Mock(side_effect=ValueError('bad signature'));self.core.state_value=Mock()
        with self.assertRaisesRegex(ValueError,'bad signature'):c.read_state(SimpleNamespace(repo=Path('.')),self.head,self.pin,self.code)
        self.core.state_value.assert_not_called()
    def test_rollback_pointer_exact(self):
        self.core.p=SimpleNamespace(tree_files=lambda *x:{'auto-approval.json':canon({'kind':c.ROLLBACK})});self.core.AUTO_FILES=set();self.core.parse_json=json.loads
        state={'previous':self.entry,'lastAttempt':{'status':'ROLLBACK_CANDIDATE'}};got=c.published_entry(Path('.'),'0'*40,{}, {'releaseId':self.entry['releaseId']},{},self.pin,self.code,state,'2','a','b');self.assertTrue(c.same_entry(got,self.entry));self.assertEqual(got['runId'],'2')
        with self.assertRaises(ValueError):c.published_entry(Path('.'),'0'*40,{}, {'releaseId':'0'*64},{},self.pin,self.code,state,'2','a','b')
    def test_manual_entry_attested_wrapper(self):
        self.core.p=SimpleNamespace(tree_files=lambda *x:{'auto-approval.json':canon({'kind':c.MANUAL})});self.core.AUTO_FILES=set();self.core.parse_json=json.loads
        got=c.published_entry(Path('.'),'0'*40,{'release-manifest.json':canon({'approvalSha256':'1'*64})},{'releaseId':'2'*64},{},self.pin,self.code,{},'2','a','b');self.assertEqual(got['approvalType'],'manual');self.assertEqual(got['releaseCommit'],'0'*40);self.assertEqual(got['approvalSha256'],'1'*64)
if __name__=='__main__':unittest.main()
