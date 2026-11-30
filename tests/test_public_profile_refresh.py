"""Mandatory synthetic end-to-end media test; no private fixture or network required."""
import sys,unittest,json,copy,tempfile,zipfile,hashlib,io,base64
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import public_profile as profile
import pages_release as pages
from prepare_approved_inputs import prepare
from release_store import canon
from static_build import sha,ASSETS
from persist_draft import manifest
from media_catalog import inventory
from fetch_f1db import REQUIRED

def blob(b):return hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest()
SVG=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0L9 9"/></svg>'
FLAGS=b'export const FLAGS={};\n'
AT='2026-11-28T00:00:00+00:00'
class Response(io.BytesIO):
    def __init__(self,b,url):super().__init__(b);self.url=url
    def geturl(self):return self.url

class ProfileFixture:
    def __init__(self,td):
        self.dir=Path(td);self.archive=self.dir/'future.zip';self.source_commit='b'*40
        tables={'races':'id,year,round,date,circuitId,circuitLayoutId\n1,2026,1,2026-01-01,test-track,test-layout\n2,2027,1,2027-03-01,test-track,test-layout\n3,2028,1,2028-03-01,test-track,test-layout\n','circuits-layouts':'id,circuitId\ntest-layout,test-track\n','countries':'id,name,demonym,alpha2Code\nxx,Test Country,Test,xx\n','drivers':'id\n','constructors':'id\n'}
        with zipfile.ZipFile(self.archive,'w') as z:
            for n in sorted(REQUIRED|{'f1db-circuits-layouts.csv'}):z.writestr(n,tables.get(n[5:-4],'id\n'))
        self.newhash=sha(self.archive.read_bytes());self.oldhash='a'*64
        d=json.loads((ROOT/'examples/synthetic-dataset.json').read_bytes());d['datasetStatus']='draft';d['circuits'][0]['id']='f1db:test-track';e=d['events'][0];e.update(status='scheduled',externalEventId='f1db:race-1',grandPrixKey='f1db:gp-1',circuitId='f1db:test-track');e['sessions'][0].update(status='scheduled',results=[])
        for i,driver in enumerate(d['drivers']):driver.update(givenName='Test',familyName='ab'[i],birthDate='1999-01-01')
        self.old=self.source(d,self.oldhash,'v2026.21.0');new=copy.deepcopy(d)
        for y,i in [(2027,2),(2028,3)]:
            ev=copy.deepcopy(e);ev.update(id=f'{y}-R01',season=y,date=f'{y}-03-01',externalEventId=f'f1db:race-{i}');ev['sessions'][0]['id']=f'{y}-R01-race';new['events'].append(ev)
        self.new=self.source(new,self.newhash,'v2027.1.0');self.raw=canon(self.new);self.meta=canon(manifest(self.raw,{'tag':'v2027.1.0','sha256':self.newhash},None))
        self.oldraw=canon(self.old);self.oldmeta=canon(manifest(self.oldraw,{'tag':'v2026.21.0','sha256':self.oldhash},None));self.oldapproved=canon(dict(self.old,datasetStatus='verified'))
        self.media=canon(dict(version=1,photos={},logos={},circuits={'test-layout':dict(src='data:image/svg+xml;base64,'+base64.b64encode(SVG).decode(),source='https://github.com/f1db/f1db/blob/'+'c'*40+'/src/assets/circuits/black/test-layout.svg',author='F1DB / Jules Roy',license='CC BY 4.0',licenseUrl='https://creativecommons.org/licenses/by/4.0/')},eventLayouts={'f1db:race-1':[2026,'f1db:test-track','test-layout',self.old['sources'][0]['id']]},countryCodes={'Test Country':'xx','Test':'xx'}))
        rows=[dict(x,verificationStatus='verified',publicAllowed='YES',reviewGroup='fixture',evidence='https://example.invalid/test-only',reviewDecision='eligible_after_approval',candidateEligible='YES') for x in inventory(self.media,FLAGS)]
        self.reg=profile.csv_data(rows);self.mm=canon(pages.media_manifest(self.media,self.reg,FLAGS,self.oldapproved,'v2026.21.0','2.0.0'))
        self.license=b'synthetic test license';self.readme=b'Jules Roy; Creative Commons Attribution 4.0 International License';self.pinfile=self.dir/'source.json';self.pinfile.write_bytes(canon({'licenseBlob':blob(self.license)}))
    def source(self,d,digest,tag):
        d=copy.deepcopy(d);sid='f1db:archive-'+digest;d['sources'][0].update(id=sid,provider='F1DB',revision=tag,sha256=digest)
        def rec(x):
            if isinstance(x,dict):
                for k,v in x.items():
                    if k=='sourceIds':x[k]=[sid]
                    else:rec(v)
            elif isinstance(x,list):
                for v in x:rec(v)
        rec(d);return d
    def fetch(self,req,timeout):
        u=req.full_url
        if '/commits/' in u:b=canon({'sha':self.source_commit})
        elif '/git/trees/' in u:b=canon({'truncated':False,'tree':[dict(path=n,sha=blob(v),mode='100644',type='blob') for n,v in [('LICENSE',self.license),('README.md',self.readme),('src/assets/circuits/black/test-layout.svg',SVG)]]})
        elif u.endswith('/LICENSE'):b=self.license
        elif u.endswith('/README.md'):b=self.readme
        else:raise AssertionError('unexpected download '+u)
        return Response(b,u)
    def refresh(self):
        with patch.object(profile,'SOURCE',self.pinfile),patch('urllib.request.urlopen',self.fetch):return profile.refresh(self.raw,self.archive,self.oldapproved,self.media,self.reg,FLAGS,self.mm,verify_source=True)
    def receipt(self,raw,meta,media,reg,source):
        return canon(dict(sourceDataCommit=source,officialSha256=sha(raw),draftManifestSha256=sha(meta),mediaSha256=sha(media),candidateRightsSha256=sha(reg),flagsSha256=sha(FLAGS),independentVerification='passed',rightsDecision='approved',owner='synthetic fixture',architect='synthetic fixture',evidenceReference='test only',approvedAt=AT))
    def approved(self,raw,meta,media,reg,source):
        receipt=self.receipt(raw,meta,media,reg,source);return prepare(raw,meta,media,reg,FLAGS,receipt,sha(receipt))
    def code(self):return {n:(ROOT/'web/preview'/n).read_bytes() if n!='media.mjs' else FLAGS for n in set(ASSETS)-{'visual-media.json'}}

class RefreshTests(unittest.TestCase):
    def test_refresh_to_materialize(self):
        with tempfile.TemporaryDirectory() as td:
            f=ProfileFixture(td);media,reg,binding,r=f.refresh();self.assertEqual(r['status'],'MEDIA_CANDIDATE_ONLY');self.assertFalse(r['publicationAuthorized']);self.assertFalse(binding['rightsReviewed']);self.assertEqual(json.loads(media)['circuits'],json.loads(f.media)['circuits']);self.assertEqual(len(json.loads(media)['eventLayouts']),3)
            files=f.approved(f.raw,f.meta,media,reg,'d'*40);rows=pages.rights_check(media,FLAGS,files['media/rights-register.csv'],json.loads(files['data/official.json']));e=rows['circuits','test-layout']['evidence'];self.assertTrue(e.startswith('https://github.com/f1db/f1db/blob/'));self.assertIn(blob(SVG),e);self.assertIn(sha(SVG),e);self.assertIn(f.source_commit,e)
            site,desc=pages.materialize(f.code(),files['data/official.json'],files['data/manifest.json'],media,files['media/rights-register.csv']);self.assertEqual(site['visual-media.json'],media);self.assertIn(b'Jules Roy',site['SOURCE.txt']);self.assertEqual(desc['mediaSha256'],sha(media))
    def test_reject_wrong_previous_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            f=ProfileFixture(td)
            with self.assertRaisesRegex(ValueError,'previous media manifest'):profile.refresh(f.raw,f.archive,f.oldapproved,f.media,f.reg,FLAGS,b'{}')
    def test_no_rights_self_grant(self):
        with tempfile.TemporaryDirectory() as td:
            f=ProfileFixture(td);media,reg,_,_=f.refresh()
            with self.assertRaisesRegex(ValueError,'unapproved'):pages.rights_check(media,FLAGS,reg,dict(f.new,datasetStatus='verified'))
if __name__=='__main__':unittest.main()
