"""Tools-only release provenance and file-boundary checks in disposable Git repos."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
import build_release as release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.repo=self.root/'repo';self.repo.mkdir()
        self.git('init','-b','post-quantum')
        for name,source in release.FILES.items():
            p=self.repo/source;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('fixture '+name+'\n')
        for source in ('src/native.cpp','contrib/pq-tools/private-vault.json'):
            p=self.repo/source;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('DO NOT SHIP\n')
        self.git('add','.');self.commit()
        self.out=self.root/'candidate.zip'

    def git(self,*args):return subprocess.check_output(['git','-C',str(self.repo),*args],stderr=subprocess.PIPE)
    def commit(self):self.git('-c','user.name=Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-m','fixture')

    def test_exact_allowlist_and_manifest_hashes(self):
        data,commit=release.archive_bytes(self.repo)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            prefix=release.ROOT+'/'
            self.assertEqual(set(z.namelist()),{prefix+n for n in release.FILES}|{prefix+'MANIFEST.json'})
            manifest=json.loads(z.read(prefix+'MANIFEST.json'))
            self.assertEqual(manifest['source_commit'],commit)
            self.assertFalse(manifest['on_chain_quantum_protection'])
            for item in manifest['files']:
                self.assertEqual(hashlib.sha256(z.read(prefix+item['path'])).hexdigest(),item['sha256'])
            self.assertNotIn(b'DO NOT SHIP',b''.join(z.read(n) for n in z.namelist()))

    def test_export_is_repeatable_for_same_commit(self):
        a=release.build(self.repo,self.out)
        b=release.build(self.repo,self.root/'other.zip')
        self.assertEqual(a['sha256'],b['sha256'])
        self.assertEqual(self.out.read_bytes(),(self.root/'other.zip').read_bytes())
        self.assertIn(a['sha256'],Path(a['checksum']).read_text())

    def test_dirty_and_untracked_work_are_not_exported(self):
        before,_=release.archive_bytes(self.repo)
        (self.repo/'contrib/pq-tools/pqvault.py').write_text('uncommitted edit\n')
        (self.repo/'contrib/pq-tools/more-secret-keys.json').write_text('PRIVATE\n')
        (self.repo/'src/native.cpp').write_text('native experiment changed\n')
        after,_=release.archive_bytes(self.repo)
        self.assertEqual(before,after)

    def test_existing_zip_or_checksum_not_overwritten(self):
        self.out.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):release.build(self.repo,self.out)
        self.assertEqual(self.out.read_bytes(),b'keep')
        self.out.unlink();checksum=self.out.with_name(self.out.name+'.sha256');checksum.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):release.build(self.repo,self.out)
        self.assertFalse(self.out.exists());self.assertEqual(checksum.read_bytes(),b'keep')

    def test_symlink_output_refused(self):
        target=self.root/'absent';self.out.symlink_to(target)
        with self.assertRaises(FileExistsError):release.build(self.repo,self.out)
        self.assertFalse(target.exists())

    def test_missing_or_symlink_committed_source_refused(self):
        source=self.repo/'contrib/pq-tools/pqvault.py';source.unlink();source.symlink_to('/does/not/exist')
        self.git('add','.');self.commit()
        with self.assertRaises(ValueError):release.build(self.repo,self.out)
        self.assertFalse(self.out.exists())
        source.unlink();self.git('add','.');self.commit()
        with self.assertRaises(ValueError):release.build(self.repo,self.out)
        self.assertFalse(self.out.exists())

    def test_invalid_revision_and_filename_create_nothing(self):
        with self.assertRaises(subprocess.CalledProcessError):release.build(self.repo,self.out,'not-a-real-commit')
        with self.assertRaises(ValueError):release.build(self.repo,self.root/'invalid\nname.zip')
        self.assertFalse(self.out.exists())


if __name__=='__main__':unittest.main()
