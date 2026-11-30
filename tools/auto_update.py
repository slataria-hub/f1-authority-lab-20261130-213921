"""F1-012.5 orchestration of existing DRAFT tools. No Pages deployment or approval.
Read-only by default. Optional DRAFT persistence is separately enabled by owner.
"""
import argparse
import os
from pathlib import Path
from activate_update import json_bytes, parse, private_path, stamp
from fetch_f1db import latest
from persist_draft import Store, verify, check_release, manifest, release_record
from prepare_update import prepare
from pages_release import authorize, resolve_inputs, materialize, tree_files, commit_id
from repository_audit import inspect_bytes
from incremental_review import review
from static_build import sha

REPO='slataria-hub/formula1'

def approved_baseline(store):
    # Exact known published seed or independently attested state, never HEAD f1-releases.
    from auto_release import ACTIVE_POLICY as POLICY, policy_value, fetch_refs, load_state, baseline, manual_files, STATE
    from auto_release import remote_head
    from static_build import sha
    raw=POLICY.read_bytes();policy=parse(raw);fetch_refs(store)
    if remote_head(store,STATE) is not None:
        pin=os.environ.get('F1_AUTO_POLICY_SHA256','');code=os.environ.get('F1_AUTO_TRUSTED_COMMIT','')
        pol=policy_value(raw,pin,code);_,state=load_state(store,pol,pin,code)
        return baseline(store,pol,pin,code,state)
    if policy.get('version')==2:raise ValueError('migration required; no v2 bootstrap')
    seed=policy['seed'];pin=os.environ.get('F1_APPROVAL_SHA256','')
    if seed['approvalSha256']!=pin:raise ValueError('manual baseline pin differs; explicit state reconciliation required')
    files,d=manual_files(store.repo,seed)
    from post_deploy_smoke import check
    check(files)
    source=d['sourceDataCommit'];origin=tree_files(store.repo,source,{'official.json','manifest.json'})
    old=verify(origin['official.json'],parse(origin['manifest.json']));_,df,mf=resolve_inputs(store.repo,d)
    return d['dataCommit'],source,old,dict(releaseCommit=seed['releaseCommit'],releaseId=d['releaseId'],official=df['official.json'],media=mf['visual-media.json'],registry=mf['rights-register.csv'],flags=files['media.mjs'],manifest=mf['manifest.json'])

def run(store,output,*,persist=False,expected_tag=None,expected_hash=None,expected_parent=None,baseline_override=None,require_media=False):
    out=private_path(output);out.mkdir(parents=True,exist_ok=False)
    r=dict(status='BLOCKED',attemptedAt=stamp(),publicationAuthorized=False,independentVerification='pending',persisted=False,operationalStatus='DISABLED_NOT_CHECKED')
    try:
        head,raw,meta=store.load();r['draftBefore']=head
        if expected_parent is not None and head!=expected_parent:raise ValueError('draft advanced since read-only review')
        asset=latest();check_release(meta['release'],asset);r['observedRelease']=release_record(asset)
        if expected_tag is not None and asset['tag']!=expected_tag or expected_hash is not None and asset['sha256']!=expected_hash:raise ValueError('upstream changed since read-only review')
        same=release_record(asset)==meta['release'];r['archiveDownloaded']=False if same else None
        if same:
            candidate=raw;new=verify(raw,meta);r['sourceStatus']='UNCHANGED_TAG'
        else:
            (out/'baseline.json').write_bytes(raw)
            rep=prepare(out/'baseline.json',out/'prepared',out/'cache',observed_asset=asset)
            candidate=(out/'prepared/candidate.json').read_bytes()
            if rep['status']!='draft_ready' or rep['publicationAuthorized'] is not False or rep['candidateSha256']!=sha(candidate):raise ValueError('invalid preparation result')
            new=verify(candidate,manifest(candidate,asset,head));r['sourceStatus']='NEW_DRAFT';r['archiveDownloaded']=rep['release']['result']=='DOWNLOADED'
        approved,source,old,prev=baseline_override if baseline_override is not None else approved_baseline(store);r.update(approvedCommit=approved,approvedSourceCommit=source,baselineReleaseCommit=prev.get('releaseCommit'),baselineReleaseId=prev.get('releaseId'),candidateSha256=sha(candidate))
        if source==head and same:
            r['reviewStatus']='NO_SPORTING_CHANGE';r['status']='NO_CHANGE';r['draftAfter']=head
            return r
        evidence=review(old,new);evidence.update(approvedCommit=approved,approvedSourceCommit=source,candidateSha256=sha(candidate),sourceRelease=release_record(asset),checkedAt=stamp())
        proof=json_bytes(evidence);(out/'independent-review.json').write_bytes(proof)
        r.update(reviewStatus=evidence['status'],reviewSha256=sha(proof),reviewChecks=len(evidence['checks']),reviewBlocked=sum(x['status']!='PASS' for x in evidence['checks']))
        from cloud02_verifier import safe_summary
        r['reviewDiagnostics']=evidence.get('diagnostics',safe_summary(evidence))
        print('F1_REVIEW_SUMMARY',json_bytes(r['reviewDiagnostics']).decode('utf-8'),flush=True)
        if not same and persist:
            # Only official DRAFT data, not local reports, source code, media or user state.
            m=manifest(candidate,asset,head)
            if any(inspect_bytes(n,b) for n,b in [('official.json',candidate),('manifest.json',json_bytes(m))]):raise ValueError('DRAFT security audit failed')
            r['draftAfter']=store.save(candidate,m,head);r['persisted']=True
        else:r['draftAfter']=head
        # Media is a separate candidate, never a reason to discard structurally valid sports DRAFT.
        archive=out/'cache'/asset['tag']/asset['sha256']/'f1db-csv.zip'
        if require_media and evidence['status']=='PASS_SCOPE_ONLY' and not archive.is_file() and prev.get('media'):
            from fetch_f1db import acquire
            archive,_=acquire(asset,out/'cache')
        if evidence['status']=='PASS_SCOPE_ONLY' and archive.is_file() and prev.get('media'):
            try:
                from public_profile import refresh
                media,reg,binding,report=refresh(candidate,archive,*(prev[k] for k in ('official','media','registry','flags','manifest')),verify_source=True)
                dest=out/'media-candidate';dest.mkdir()
                for n,b in [('visual-media.json',media),('rights-register-candidate.csv',reg),('binding.json',json_bytes(binding)),('report.json',json_bytes(report))]:(dest/n).write_bytes(b)
                r.update(mediaStatus=report['status'],mediaSha256=sha(media),mediaRightsSha256=sha(reg))
            except Exception as exc:r.update(mediaStatus='BLOCKED',mediaErrorType=type(exc).__name__)
        else:r['mediaStatus']='BLOCKED_NO_NEW_ARCHIVE'
        r['status']='NO_CHANGE' if evidence['status']=='NO_SPORTING_CHANGE' else 'DRAFT_REVIEW_REQUIRED' if evidence['status']=='BLOCKED' else 'DRAFT_CANDIDATE_ONLY'
        return r
    except Exception as exc:
        r.update(status='BLOCKED',errorType=type(exc).__name__)
        raise
    finally:
        r['finishedAt']=stamp();(out/'summary.json').write_bytes(json_bytes(r))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);p.add_argument('--persist-draft',action='store_true');p.add_argument('--expected-tag');p.add_argument('--expected-hash');p.add_argument('--expected-parent');a=p.parse_args()
    try:
        if a.persist_draft and not (os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_REF')=='refs/heads/main' and os.environ.get('F1_DRAFT_PERSIST_ENABLED')=='true' and a.expected_tag and a.expected_hash and a.expected_parent and os.environ.get('F1_DATA_GIT_TOKEN')):
            raise ValueError('DRAFT write requires explicit owner-enabled CI and exact read-only result')
        result=run(Store(),a.output,persist=a.persist_draft,expected_tag=a.expected_tag,expected_hash=a.expected_hash,expected_parent=a.expected_parent)
        # Only bounded metadata in logs/outputs. Evidence never uploaded as a public artifact.
        print(json_bytes(result).decode())
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:
                for k,v in {'status':result['status'],'tag':result['observedRelease']['tag'],'archive_sha':result['observedRelease']['sha256'],'parent':result['draftBefore'],'source_status':result['sourceStatus']}.items():f.write(f'{k}={v}\n')
        return 0
    except Exception as e:print('AUTOMATION_BLOCKED:',type(e).__name__);return 1
if __name__=='__main__':raise SystemExit(main())
