"""Create a separate LOCAL reduced-media candidate; never grant publication or write Git.
Inputs must be the exact independently catalogued snapshot. Output is not a release.
"""
import argparse, base64, csv, hashlib, io, json, re, shutil, tempfile
from pathlib import Path
from static_build import parse_json, sha, media_info
from media_catalog import inventory, FIELDS
from sync_media import targets, exact_source, resolve_archive
from repository_audit import inspect_bytes
from activate_update import private_path
from validate_data import ROOT

SOURCE=ROOT/'references/F1-012.4_circuit_sources.json'
ORIGINAL_MEDIA='a405ec3d411d8f27bad96ff047d2bf81b527bb35e91d7d5080b923e612283ef4'
ORIGINAL_OFFICIAL='9ce80d14bcc406f97f6a977a3cf005bf68878abf818eb52a40763190703a6807'
ORIGINAL_FLAGS='becdc8d20824210289909bd8a77fa9f1e643a2b6363184f81f5ce7a1b2d5198d'
ORIGINAL_REGISTER='74413125dfbf05cdfc21ccdb8c596b9398f546a611800e936e8163dc008660ef'
EXTRA=['reviewGroup','evidence','reviewDecision','candidateEligible']

def csv_data(rows):
    f=io.StringIO(newline=''); w=csv.DictWriter(f,fieldnames=FIELDS+EXTRA,lineterminator='\n');w.writeheader();w.writerows(rows);return f.getvalue().encode('utf-8-sig')

def strip_flags(raw):
    if sha(raw)!=ORIGINAL_FLAGS:raise ValueError('local flags module differs from reviewed version')
    text=raw.decode('utf-8')
    text,n=re.subn(r'^export const FLAGS=\{[^\n]*\};\s*$', 'export const FLAGS={};',text,flags=re.M)
    if n!=1 or 'data:image/' in text:raise ValueError('unexpected embedded images')
    return text.replace(' Flag glyph rasterizations: Noto Emoji (SIL OFL 1.1). No font distributed.',' Public candidate: textual country codes only.').encode()

def review(official,media,flags,register,archive):
    if (sha(official),sha(media),sha(flags),sha(register))!=(ORIGINAL_OFFICIAL,ORIGINAL_MEDIA,ORIGINAL_FLAGS,ORIGINAL_REGISTER):raise ValueError('input differs from reviewed snapshot')
    d=parse_json(official);pack=parse_json(media);s=exact_source(d);e=parse_json(SOURCE.read_bytes())
    if s['revision']!=e['sourceTag'] or s['sha256']!=e['archiveSha256']:raise ValueError('source differs')
    archive=resolve_archive(s,archive);t=targets(d,archive,s)
    if t['eventLayouts']!=pack['eventLayouts'] or t['countryCodes']!=pack['countryCodes']:raise ValueError('mapping differs from archive')
    source_base='https://github.com/f1db/f1db/blob/'+e['sourceCommit']+'/'
    if set(e['gitBlobs'])!=set(pack['circuits']):raise ValueError('circuit coverage differs')
    for k,item in pack['circuits'].items():
        b=base64.b64decode(item['src'].split(',',1)[1],validate=True)
        if hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest()!=e['gitBlobs'][k] or item['license']!='CC BY 4.0' or item['author']!='F1DB / Jules Roy':raise ValueError('circuit source mismatch')
    actual=list(csv.DictReader(io.StringIO(register.decode('utf-8-sig'))))
    expected=inventory(media,flags)
    if actual!=[{k:str(v) for k,v in x.items()} for x in expected]:raise ValueError('register does not match original inputs')
    reviewed=[]
    for row in actual:
        r=dict(row);g=r['objectType']; k=r['objectId'];r['reviewGroup']=sha((r['sha256']+'\0'+r['source']).encode()) if r['sha256'] else 'country:'+k
        r['candidateEligible']='YES' if g in ('circuits','countryCodeMapping') else 'NO';r['publicAllowed']='NO'
        if g=='circuits':
            r.update(verificationStatus='source_bytes_verified_pending_release_approval',reviewDecision='eligible_after_approval',evidence=source_base+'src/assets/circuits/black/'+k+'.svg ; '+source_base+'LICENSE ; '+source_base+'README.md ; git blob '+e['gitBlobs'][k]);r['attribution']=f'{k} — F1DB / Jules Roy; CC BY 4.0; {source_base}src/assets/circuits/black/{k}.svg; https://creativecommons.org/licenses/by/4.0/; unchanged SVG embedded as data URI.'
        elif g=='countryCodeMapping':
            r.update(verificationStatus='archive_mapping_verified_pending_release_approval',reviewDecision='eligible_after_approval',evidence='https://github.com/f1db/f1db/releases/tag/'+s['revision']+' ; archive SHA-256 '+s['sha256'])
        elif g=='photos':
            evidence=r['source']
            status='individual_source_version_and_derivative_pending'
            if k in ('f1db:adrian-sutil','f1db:alex-yoong'):status='source_page_license_author_match_exact_thumbnail_pending'
            r.update(verificationStatus=status,reviewDecision='additional_review_required_excluded',evidence=evidence)
        elif g=='logos':r.update(verificationStatus='individual_source_trademark_period_pending',reviewDecision='additional_review_required_excluded',evidence=r['source'])
        else:r.update(verificationStatus='exact_raster_origin_pending',reviewDecision='additional_review_required_excluded',evidence='https://github.com/googlefonts/noto-emoji/blob/main/README.md ; font OFL vs assets Apache or public domain; actual raster origin unverified')
        reviewed.append(r)
    subset=dict(pack,photos={},logos={});raw=json.dumps(subset,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    sanitized=strip_flags(flags);binding=dict(version=1,mediaSha256=sha(raw),officialSha256=sha(official),rightsReviewed=False,reviewReference='F1-012.4 reduced candidate; no authorization')
    media_info(raw,d,binding,rehearsal=True,official_sha=sha(official))
    return reviewed,raw,sanitized,binding

def prepare(official,media,register,archive,output):
    out=private_path(output)
    if out.exists():raise FileExistsError('fresh output required')
    raw=Path(official).read_bytes();flags=(ROOT/'web/preview/media.mjs').read_bytes();rows,subset,safe,binding=review(raw,Path(media).read_bytes(),flags,Path(register).read_bytes(),archive)
    out.parent.mkdir(parents=True,exist_ok=True);tmp=Path(tempfile.mkdtemp(prefix='.public-candidate-',dir=out.parent))
    try:
        (tmp/'visual-media.json').write_bytes(subset);(tmp/'media.mjs').write_bytes(safe)
        (tmp/'rights-review.csv').write_bytes(csv_data(rows));(tmp/'rights-register-candidate.csv').write_bytes(csv_data([r for r in rows if r['candidateEligible']=='YES']))
        (tmp/'rehearsal-binding.json').write_text(json.dumps(binding,indent=2)+'\n')
        if out.exists():raise FileExistsError('candidate output exists')
        tmp.rename(out)
    finally:
        if tmp.exists():shutil.rmtree(tmp)
    return len(rows)

def exact_circuit_sources(source, wanted, previous):
    """Resolve the new release tag and verify exact Git blobs, reusing identical images.
    Source provenance is not itself release authorization. No photo/logo discovery.
    """
    from urllib.request import Request, urlopen
    from fetch_f1db import retry
    from collect_media import check_svg, uri
    api='https://api.github.com/repos/f1db/f1db/'
    rawbase='https://raw.githubusercontent.com/f1db/f1db/'
    def get(url, limit, authenticated=False):
        def read():
            req=Request(url,headers={'User-Agent':'F1Analytics-circuit-review/1.0','Accept':'application/vnd.github+json' if authenticated else 'application/octet-stream'})
            if authenticated:
                import os
                token=os.environ.get('F1DB_GITHUB_TOKEN','')
                if token:req.add_unredirected_header('Authorization','Bearer '+token)
            with urlopen(req,timeout=30) as f:
                if f.geturl()!=url:raise ValueError('unexpected circuit source redirect')
                b=f.read(limit+1)
            if len(b)>limit:raise ValueError('source response too large')
            return b
        return retry(read,attempts=2)
    def blob(b):return hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest()
    tag=source['revision']
    if not re.fullmatch(r'v\d+\.\d+\.\d+',tag):raise ValueError('invalid F1DB release tag')
    commit=parse_json(get(api+'commits/'+tag,2_000_000,True))['sha']
    if not re.fullmatch(r'[0-9a-f]{40}',commit):raise ValueError('source commit invalid')
    tree=parse_json(get(api+'git/trees/'+commit+'?recursive=1',30_000_000,True))
    if tree.get('truncated') is not False:raise ValueError('source tree truncated')
    entries={x['path']:x for x in tree['tree'] if x['type']=='blob' and x.get('mode')=='100644'}
    # Exact original license text; changed license requires independent review.
    expected_license=parse_json(SOURCE.read_bytes())['licenseBlob']
    if entries['LICENSE']['sha']!=expected_license:raise ValueError('source license changed; independent review required')
    license_bytes=get(rawbase+commit+'/LICENSE',1_000_000)
    readme=get(rawbase+commit+'/README.md',1_000_000)
    if blob(license_bytes)!=expected_license or blob(readme)!=entries['README.md']['sha'] or b'Jules Roy' not in readme or b'Creative Commons Attribution 4.0 International License' not in readme:raise ValueError('source license/attribution not verified')
    items={};proof={};missing=[]
    for k in sorted(wanted):
        if not re.fullmatch(r'[a-z0-9-]+',k):raise ValueError('invalid layout key')
        path='src/assets/circuits/black/'+k+'.svg';entry=entries.get(path)
        if not entry:missing.append(k);continue
        old=previous.get(k);oldb=base64.b64decode(old['src'].split(',',1)[1],validate=True) if old else None
        if oldb is not None and blob(oldb)==entry['sha']:
            b=check_svg(oldb);item=old
        else:
            b=check_svg(get(rawbase+commit+'/'+path,1_000_000));
            if blob(b)!=entry['sha']:raise ValueError('layout blob mismatch')
            item=dict(src=uri(b,'svg+xml'),source='https://github.com/f1db/f1db/blob/'+commit+'/'+path,author='F1DB / Jules Roy',license='CC BY 4.0',licenseUrl='https://creativecommons.org/licenses/by/4.0/')
        items[k]=item;proof[k]={'sourceCommit':commit,'gitBlob':entry['sha'],'sha256':sha(b),'licenseBlob':expected_license,'readmeBlob':entries['README.md']['sha'],'sameBytes':oldb==b}
    return items,proof,missing


def refresh(official, archive, previous_official, previous_media, previous_registry, previous_flags, previous_manifest, *, verify_source=False):
    """Prepare a candidate from previously approved bytes and exact new archive.
    No new image is granted rights; missing layouts are explicitly reported.
    The original first-release review/CLI remains intact.
    """
    from pages_release import rights_check, media_manifest
    from activate_update import draft
    from media_catalog import inventory
    d=draft(official);old=parse_json(previous_official);pack=parse_json(previous_media)
    source=exact_source(d);oldsource=exact_source(old)
    if old.get('datasetStatus')!='verified' or parse_json(previous_manifest)!=media_manifest(previous_media,previous_registry,previous_flags,previous_official,oldsource['revision'],old['schemaVersion']):
        raise ValueError('previous media manifest mismatch')
    if b'export const FLAGS={};' not in previous_flags or b'data:image/' in previous_flags or pack['photos'] or pack['logos']:
        raise ValueError('only previously approved circuits-only profile is supported')
    rights=rights_check(previous_media,previous_flags,previous_registry,old)
    archive=resolve_archive(source,archive); t=targets(d,archive,source)
    # Retain exact approved image bytes and provenance. Do not reuse an unknown layout ID.
    # Existing layouts may have changed geometry under the same ID; new source proof is required
    # for every target SVG, including unchanged IDs, before this candidate may be approved.
    known=set(pack['circuits']); wanted=set(t['layouts']);missing=sorted(wanted-known); proof={}
    items={k:pack['circuits'][k] for k in sorted(known&wanted)}
    if verify_source:items,proof,missing=exact_circuit_sources(source,wanted,pack['circuits'])
    subset=dict(pack,photos={},logos={},circuits=items,
                eventLayouts={k:v for k,v in t['eventLayouts'].items() if v[2] in items},countryCodes=t['countryCodes'])
    raw=json.dumps(subset,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    rows=[]
    for e in inventory(raw,previous_flags):
        k=(e['objectType'],e['objectId']);oldrow=rights.get(k)
        r=dict(e,publicAllowed='NO',candidateEligible='NO',reviewDecision='additional_review_required_excluded',reviewGroup=sha((e['sha256']+'\0'+e['source']).encode()),evidence='https://github.com/f1db/f1db/releases/tag/'+source['revision']+' ; archive SHA-256 '+source['sha256'])
        if e['objectType']=='circuits' and e['objectId'] in proof:
            z=proof[e['objectId']];r.update(verificationStatus='source_bytes_verified_pending_release_approval',candidateEligible='YES',reviewDecision='eligible_after_approval',evidence='https://github.com/f1db/f1db/blob/'+z['sourceCommit']+'/src/assets/circuits/black/'+e['objectId']+'.svg ; '+json.dumps(z,sort_keys=True,separators=(',',':')),attribution=(oldrow['attribution'] if oldrow and z['sameBytes'] else f"{e['objectId']} — F1DB / Jules Roy; CC BY 4.0; {e['source']}; https://creativecommons.org/licenses/by/4.0/; unchanged SVG embedded as data URI."))
        elif oldrow and e['objectType']=='circuits':
            r.update(attribution=oldrow['attribution'],verificationStatus='prior_bytes_approved_new_source_check_pending',evidence=oldrow.get('evidence',oldrow['source'])+' ; verify exact new tag SVG')
        elif e['objectType']=='countryCodeMapping':
            r.update(verificationStatus='archive_mapping_verified_pending_release_approval',candidateEligible='YES',reviewDecision='eligible_after_approval')
        rows.append(r)
    binding=dict(version=1,mediaSha256=sha(raw),officialSha256=sha(official),rightsReviewed=False,reviewReference='F1-012.5 refresh; new-tag SVG rights pending')
    media_info(raw,d,binding,rehearsal=True,official_sha=sha(official))
    report=dict(status='MEDIA_CANDIDATE_ONLY' if verify_source and not missing and not t['unmappedEvents'] else 'BLOCKED_MEDIA_REVIEW',sourceProof=proof,sourceTag=source['revision'],archiveSha256=source['sha256'],previousMediaSha256=sha(previous_media),mediaSha256=sha(raw),officialSha256=sha(official),missingLayouts=missing,unmappedEvents=t['unmappedEvents'],publicationAuthorized=False)
    return raw,csv_data(rows),binding,report

def main():
    import sys
    if len(sys.argv)>1 and sys.argv[1]=='refresh':
        p=argparse.ArgumentParser(description='DRAFT refresh only');
        for k in ('official','archive','previous-official','previous-media','previous-registry','previous-flags','previous-manifest','output'):p.add_argument('--'+k,required=True)
        p.add_argument('--verify-source',action='store_true');a=p.parse_args(sys.argv[2:]);out=private_path(a.output)
        try:
            raw,reg,binding,report=refresh(Path(a.official).read_bytes(),a.archive,*(Path(getattr(a,k)).read_bytes() for k in ('previous_official','previous_media','previous_registry','previous_flags','previous_manifest')),verify_source=a.verify_source)
            out.mkdir(parents=True,exist_ok=False)
            for n,b in [('visual-media.json',raw),('rights-register-candidate.csv',reg),('rehearsal-binding.json',json.dumps(binding,indent=2).encode()),('refresh-report.json',json.dumps(report,indent=2).encode())]:(out/n).write_bytes(b)
            print('MEDIA_REFRESH_REVIEW_REQUIRED');return 0
        except Exception as e:print('MEDIA_REFRESH_BLOCKED:',type(e).__name__);return 1
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--official',required=True);p.add_argument('--media',required=True);p.add_argument('--register',required=True);p.add_argument('--archive',required=True);p.add_argument('--output',required=True);a=p.parse_args()
    try:print('PUBLIC_PROFILE_CANDIDATE_ONLY:',prepare(a.official,a.media,a.register,a.archive,a.output),'rows; no approval or upload');return 0
    except Exception as e:print('PUBLIC_PROFILE_BLOCKED:',type(e).__name__);return 1
if __name__=='__main__':raise SystemExit(main())
