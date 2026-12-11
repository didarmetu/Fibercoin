#!/usr/bin/env python3
"""Export an explicit committed tools-only allowlist. No tag, push or publishing.

Uses Git objects, not working-tree files; private/untracked/native files cannot
enter the ZIP through directory traversal or automatic directory collection.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = 'Fibercoin-PQ-Optional-Tools'
FILES = {
    'contrib/pq-tools/pqvault.py':'contrib/pq-tools/pqvault.py',
    'contrib/pq-tools/test_pqvault.py':'contrib/pq-tools/test_pqvault.py',
    'README.md':'contrib/pq-tools/README.md',
    'contrib/pq-tools/requirements.txt':'contrib/pq-tools/requirements.txt',
    'doc/pq-tools-release-scope.md':'doc/pq-tools-release-scope.md',
    'COPYING':'COPYING',
}
MAX_SOURCE_FILE = 128*1024


def git(repo,*args):
    return subprocess.check_output(['git','-C',str(repo),*args],stderr=subprocess.PIPE)


def archive_bytes(repo, ref='HEAD'):
    repo = Path(git(repo,'rev-parse','--show-toplevel').decode().strip())
    commit = git(repo,'rev-parse','--verify','--end-of-options',ref+'^{commit}').decode().strip()
    if not re.fullmatch(r'[0-9a-f]{40}',commit): raise ValueError('Expected a complete Git commit ID')
    payload={}; evidence=[]
    for name,source in sorted(FILES.items()):
        listing = git(repo,'ls-tree',commit,'--',source).split(None,1)
        if not listing: raise ValueError('Missing committed source file: '+source)
        mode = listing[0]
        if mode != b'100644' and mode != b'100755': raise ValueError('Expected a regular committed file: '+source)
        data = git(repo,'show',commit+':'+source)
        if len(data)>MAX_SOURCE_FILE: raise ValueError('Unexpected source size: '+source)
        payload[name]=data
        evidence.append(dict(path=name,source_path=source,size=len(data),sha256=hashlib.sha256(data).hexdigest()))
    manifest=dict(format='fibercoin-pq-tools-release-manifest-v1',source_commit=commit,
                  scope='optional-offline-tools-only',on_chain_quantum_protection=False,files=evidence)
    payload['MANIFEST.json']=(json.dumps(manifest,sort_keys=True,indent=2)+'\n').encode()
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for name,data in sorted(payload.items()):
            info=zipfile.ZipInfo(ROOT+'/'+name,date_time=(1980,1,1,0,0,0))
            info.create_system=3;info.external_attr=(stat.S_IFREG|0o644)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            archive.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    return buffer.getvalue(),commit


def build(repo,output,ref='HEAD'):
    output=Path(output)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*\.zip',output.name): raise ValueError('Use a ZIP filename containing letters, numbers, dots, hyphens or underscores')
    checksum=output.with_name(output.name+'.sha256')
    if os.path.lexists(output) or os.path.lexists(checksum): raise FileExistsError('ZIP or checksum path already exists; choose new output paths')
    data,commit=archive_bytes(repo,ref)
    digest=hashlib.sha256(data).hexdigest()
    created=[]
    try:
        for target,raw in ((output,data),(checksum,(digest+'  '+output.name+'\n').encode())):
            fd,name=tempfile.mkstemp(prefix='.pq-tools-export-',dir=target.parent)
            try:
                with os.fdopen(fd,'wb') as stream:
                    stream.write(raw);stream.flush();os.fsync(stream.fileno())
                os.chmod(name,0o644)
                os.link(name,target,follow_symlinks=False);created.append(target)
            finally:os.unlink(name)
    except BaseException:
        for target in reversed(created):target.unlink()
        raise
    return dict(source_commit=commit,zip=str(output),checksum=str(checksum),sha256=digest,
                scope='optional-offline-tools-only',published=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--ref',default='HEAD',help='Committed Git revision; local edits are never exported')
    parser.add_argument('--out',type=Path,required=True,help='New ZIP path in an existing directory')
    args=parser.parse_args()
    try:print(json.dumps(build(args.repo,args.out,args.ref),sort_keys=True))
    except (ValueError,OSError,subprocess.CalledProcessError,IndexError) as error:
        parser.exit(1,'Export failed: '+str(error)+'\n')


if __name__=='__main__':main()
