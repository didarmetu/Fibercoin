"""Malformed-input and pre-decompression policy checks."""
import io
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile
import build_release as release
import pqvault
import verify_release as verifier
import test_release as fixtures


class HardeningTests(unittest.TestCase):
    git=fixtures.ReleaseTests.git
    commit=fixtures.ReleaseTests.commit

    def setUp(self):
        fixtures.ReleaseTests.setUp(self)
        self.raw,self.sha=release.archive_bytes(self.repo)
        self.archive=self.out

    def make_zip(self,compression=zipfile.ZIP_STORED,oversized=False):
        out=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(self.raw)) as original,zipfile.ZipFile(out,'w') as result:
            entries=original.infolist()
            for index,entry in enumerate(entries):
                data=original.read(entry.filename)
                kind=zipfile.ZIP_STORED
                if index==len(entries)-1:
                    kind=compression
                    if oversized:
                        data=bytes(release.MAX_SOURCE_FILE+1)
                result.writestr(entry,data,compress_type=kind)
        self.archive.write_bytes(out.getvalue())

    def test_unsupported_codec_rejected_before_any_member_read(self):
        self.make_zip(zipfile.ZIP_BZIP2)
        with patch.object(zipfile.ZipFile,'read',side_effect=AssertionError('Content read before policy checks')):
            with self.assertRaisesRegex(ValueError,'compression'):
                verifier.verify(self.repo,self.archive,self.sha)

    def test_oversized_member_rejected_before_any_member_read(self):
        self.make_zip(zipfile.ZIP_DEFLATED,oversized=True)
        with patch.object(zipfile.ZipFile,'read',side_effect=AssertionError('Content read before size checks')):
            with self.assertRaisesRegex(ValueError,'Unsafe archive'):
                verifier.verify(self.repo,self.archive,self.sha)

    def test_regular_stored_archive_remains_accepted(self):
        self.make_zip()
        self.assertTrue(verifier.verify(self.repo,self.archive,self.sha)['verified'])

    def test_parser_recursion_becomes_a_clear_vault_error(self):
        path=self.root/'malformed.json'
        path.write_bytes(b'{}')
        path.chmod(0o600)
        with patch.object(pqvault.json,'loads',side_effect=RecursionError('deep input')):
            with self.assertRaisesRegex(ValueError,'Invalid vault JSON'):
                pqvault.read_file(path)

    def test_deep_json_cli_fails_without_traceback_or_prompt(self):
        path=self.root/'deep.json'
        path.write_bytes(b'['*2000+b'0'+b']'*2000)
        path.chmod(0o600)
        result=subprocess.run(
            [sys.executable,str(Path(pqvault.__file__)),'info','--vault',str(path)],
            capture_output=True,text=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn('Traceback',result.stderr)
        self.assertNotIn('Key-vault passphrase:',result.stderr)


if __name__=='__main__':
    unittest.main()
