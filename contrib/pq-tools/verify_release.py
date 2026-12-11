#!/usr/bin/env python3
"""Verify an optional-tools ZIP against a trusted local Git commit; never extract."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import zipfile
import subprocess
import build_release as release

MAX_ARCHIVE = 2 * 1024 * 1024


def verify(repo, archive, ref, expected_sha256=None):
    if expected_sha256 is not None and not re.fullmatch('[0-9a-f]{64}',expected_sha256):
        raise ValueError('Expected a lowercase 64-character SHA-256')
    if not hasattr(os,'O_NOFOLLOW'):
        raise ValueError('Safe archive access currently requires macOS or Linux')
    fd=os.open(str(archive),os.O_RDONLY|os.O_NOFOLLOW|getattr(os,'O_NONBLOCK',0))
    with os.fdopen(fd,'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('Archive must be a regular file')
        raw=source.read(MAX_ARCHIVE+1)
    if len(raw)>MAX_ARCHIVE:
        raise ValueError('Archive exceeds size limit')
    digest=hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest!=expected_sha256:
        raise ValueError('Archive checksum mismatch')
    expected,commit=release.archive_bytes(repo,ref)
    with zipfile.ZipFile(io.BytesIO(expected)) as trusted,zipfile.ZipFile(io.BytesIO(raw)) as candidate:
        names=candidate.namelist()
        if len(names)!=len(set(names)) or set(names)!=set(trusted.namelist()):
            raise ValueError('Unexpected or duplicate archive entries')
        entries=candidate.infolist()
        for entry in entries:
            mode=entry.external_attr>>16
            if entry.is_dir() or stat.S_IFMT(mode) not in (0,stat.S_IFREG) or entry.flag_bits&1 or entry.file_size>release.MAX_SOURCE_FILE:
                raise ValueError('Unsafe archive entry')
            if entry.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED):
                raise ValueError('Unsupported archive compression')
        for entry in entries:
            if candidate.read(entry.filename)!=trusted.read(entry.filename):
                raise ValueError('Packaged content differs from trusted commit: '+entry.filename)
    return dict(verified=True,source_commit=commit,sha256=digest,
                files=len(names),extracted=False,published=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--archive',type=Path,required=True)
    parser.add_argument('--ref',required=True,
                        help='Trusted local Git commit; never inferred from the ZIP')
    parser.add_argument('--sha256',
                        help='Optional checksum obtained through a trusted channel')
    args=parser.parse_args()
    try:
        print(json.dumps(verify(args.repo,args.archive,args.ref,args.sha256),sort_keys=True))
    except (ValueError,OSError,subprocess.CalledProcessError,
            zipfile.BadZipFile,RuntimeError,EOFError) as error:
        parser.exit(1,'Verification failed: '+str(error)+'\n')


if __name__=='__main__':
    main()
