import hashlib
import io
import os
import stat
import unittest
import warnings
import zipfile
import build_release as release
import verify_release as verifier
import test_release as fixtures


class VerificationTests(unittest.TestCase):
    git=fixtures.ReleaseTests.git
    commit=fixtures.ReleaseTests.commit

    def setUp(self):
        fixtures.ReleaseTests.setUp(self)
        self.raw,self.sha=release.archive_bytes(self.repo)
        self.archive=self.out
        self.archive.write_bytes(self.raw)

    def check(self,**kwargs):
        return verifier.verify(self.repo,self.archive,self.sha,**kwargs)

    def rewrite(self,extra=None,mutate=False,duplicate=False,symlink=False):
        out=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(self.raw)) as original,zipfile.ZipFile(out,'w') as changed:
            for name in original.namelist():
                data=original.read(name)
                if mutate and name.endswith('/pqvault.py'):
                    data+=b'changed\n'
                info=zipfile.ZipInfo(name)
                mode=(stat.S_IFLNK|0o777) if symlink and name.endswith('/pqvault.py') else (stat.S_IFREG|0o644)
                info.external_attr=mode<<16
                changed.writestr(info,data)
            if extra:
                changed.writestr(extra,b'not allowed')
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore',UserWarning)
                    name=original.namelist()[0]
                    changed.writestr(name,original.read(name))
        self.archive.write_bytes(out.getvalue())

    def test_valid_matches_trusted_commit_without_extraction(self):
        result=self.check(expected_sha256=hashlib.sha256(self.raw).hexdigest())
        self.assertTrue(result['verified'])
        self.assertFalse(result['extracted'])
        self.assertEqual(result['source_commit'],self.sha)
        self.assertEqual(set(self.root.iterdir()),{self.repo,self.archive})

    def test_wrong_or_malformed_checksum_rejected(self):
        for checksum in ('0'*64,'not-a-checksum'):
            with self.assertRaises(ValueError):
                self.check(expected_sha256=checksum)

    def test_changed_runtime_rejected(self):
        self.rewrite(mutate=True)
        with self.assertRaisesRegex(ValueError,'differs'):
            self.check()

    def test_extra_traversal_duplicate_and_symlink_entries_rejected(self):
        before=set(self.root.iterdir())
        for options in (dict(extra='../outside'),
                        dict(extra='private-vault.json'),
                        dict(duplicate=True),dict(symlink=True)):
            self.rewrite(**options)
            with self.assertRaises(ValueError):
                self.check()
        self.assertEqual(set(self.root.iterdir()),before)

    def test_wrong_trusted_revision_rejected(self):
        p=self.repo/'COPYING'
        p.write_text('new committed contents\n')
        self.git('add','.')
        self.commit()
        with self.assertRaisesRegex(ValueError,'differs'):
            verifier.verify(self.repo,self.archive,'HEAD')
        self.assertTrue(self.check()['verified'])

    def test_oversized_or_non_zip_rejected(self):
        self.archive.write_bytes(bytes(verifier.MAX_ARCHIVE+1))
        with self.assertRaisesRegex(ValueError,'size limit'):
            self.check()
        self.archive.write_bytes(b'not zip')
        with self.assertRaises(zipfile.BadZipFile):
            self.check()

    def test_symlink_or_fifo_archive_rejected(self):
        self.archive.unlink()
        self.archive.symlink_to(self.root/'absent')
        with self.assertRaises(OSError):
            self.check()
        self.archive.unlink()
        os.mkfifo(self.archive,0o600)
        with self.assertRaises(ValueError):
            self.check()


if __name__=='__main__':
    unittest.main()
