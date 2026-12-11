"""Valueless local test keys only. These tests do not load or start Fibercoin."""
import ast
import errno
import select
import signal
import time
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import pqvault as vault

PHRASE = "disposable optional-keyvault passphrase"
OTHER = "different optional-keyvault passphrase"


class VaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = bytes(range(32)); cls.doc = vault.seal(cls.seed,PHRASE)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name);self.source=self.root/'source.json'
        vault.write_new(self.source,vault.encode(self.doc))

    def test_seed_recovery_key_binding_and_scope(self):
        self.assertEqual(vault.unlock(self.doc,PHRASE),self.seed)
        self.assertFalse(vault.metadata(self.doc)['controls_fbc'])
        self.assertFalse(vault.metadata(self.doc)['on_chain_quantum_protection'])
        self.assertEqual(len(bytes.fromhex(self.doc['public_key'])),1312)
        self.assertNotIn(self.seed.hex(),json.dumps(self.doc))

    def test_new_has_fresh_keys_and_private_permissions(self):
        first,second=self.root/'one',self.root/'two'
        a=vault.new(first,PHRASE);b=vault.new(second,PHRASE)
        self.assertNotEqual(a['key_id'],b['key_id'])
        self.assertEqual(stat.S_IMODE(first.stat().st_mode),0o600)

    def test_salt_nonce_and_ciphertext_change(self):
        other=vault.seal(self.seed,PHRASE)
        for a,b in ((self.doc['kdf']['salt'],other['kdf']['salt']), (self.doc['cipher']['nonce'],other['cipher']['nonce']), (self.doc['ciphertext'],other['ciphertext'])):
            self.assertNotEqual(a,b)

    def test_backup_restore_byte_exact_and_secret_recovery(self):
        backup,restored=self.root/'backup',self.root/'restored'
        vault.recover(self.source,backup,PHRASE);vault.recover(backup,restored,PHRASE)
        self.assertEqual(self.source.read_bytes(),restored.read_bytes())
        self.assertEqual(vault.unlock(vault.read_file(restored)[0],PHRASE),self.seed)

    def test_wrong_password_creates_no_backup(self):
        target=self.root/'absent'
        with self.assertRaises(ValueError):vault.recover(self.source,target,OTHER)
        self.assertFalse(target.exists())

    def test_ciphertext_tamper_rejected(self):
        doc=copy.deepcopy(self.doc);raw=bytearray.fromhex(doc['ciphertext']);raw[0]^=1;doc['ciphertext']=raw.hex()
        with self.assertRaisesRegex(ValueError,'Wrong passphrase'):vault.unlock(doc,PHRASE)

    def test_public_metadata_authenticated_even_with_consistent_fingerprint(self):
        doc=copy.deepcopy(self.doc);replacement=vault.seal(bytes(reversed(self.seed)),PHRASE)
        doc['public_key']=replacement['public_key'];doc['key_id']=replacement['key_id']
        with self.assertRaisesRegex(ValueError,'Wrong passphrase'):vault.unlock(doc,PHRASE)

    def test_private_public_mismatch_rejected(self):
        doc=copy.deepcopy(self.doc)
        _,AESGCM,Scrypt=vault.dependencies()
        key=Scrypt(salt=bytes.fromhex(doc['kdf']['salt']),length=32,n=vault.N,r=vault.R,p=vault.P).derive(PHRASE.encode())
        doc['ciphertext']=AESGCM(key).encrypt(bytes.fromhex(doc['cipher']['nonce']),bytes(reversed(self.seed)),vault.aad(doc)).hex()
        with self.assertRaisesRegex(ValueError,'mismatch'):vault.unlock(doc,PHRASE)

    def test_rekey_preserves_identity_original_and_old_backup(self):
        target=self.root/'rekey';original=self.source.read_bytes()
        vault.rekey(self.source,target,PHRASE,OTHER)
        doc,_=vault.read_file(target)
        self.assertEqual(doc['key_id'],self.doc['key_id'])
        self.assertEqual(vault.unlock(doc,OTHER),self.seed)
        with self.assertRaises(ValueError):vault.unlock(doc,PHRASE)
        self.assertEqual(self.source.read_bytes(),original)
        self.assertEqual(vault.unlock(self.doc,PHRASE),self.seed)

    def test_unknown_schema_and_regtest_files_rejected_before_kdf(self):
        for key,value in (('format','fibercoin-pq-regtest-encrypted-v1'),('scope','mainnet'),('algorithm','ECDSA'),('private_encoding','raw-expanded')):
            doc=copy.deepcopy(self.doc);doc[key]=value
            with patch.object(vault,'dependencies',side_effect=AssertionError('KDF reached')),self.assertRaises(ValueError):vault.unlock(doc,PHRASE)

    def test_kdf_bounds_and_types_rejected_before_kdf(self):
        for key,value in (('n',2**40),('n',True),('r',0),('p',1000)):
            doc=copy.deepcopy(self.doc);doc['kdf'][key]=value
            with patch.object(vault,'dependencies',side_effect=AssertionError('KDF reached')),self.assertRaises(ValueError):vault.unlock(doc,PHRASE)

    def test_strict_hex_and_field_sizes(self):
        for key,value in (('public_key',self.doc['public_key'].upper()),('key_id','00'*32),('ciphertext','00'*47)):
            doc=copy.deepcopy(self.doc);doc[key]=value
            with self.assertRaises(ValueError):vault.validate(doc)

    def test_duplicate_and_invalid_json(self):
        for data in (b'{"format":1,"format":2}',b'[]',b'\xff',b'{'):
            p=self.root/'bad';p.write_bytes(data);p.chmod(0o600)
            with self.assertRaises(ValueError):vault.read_file(p)

    def test_oversized_source_rejected(self):
        p=self.root/'big';p.write_bytes(b' '* (vault.MAX_FILE+1));p.chmod(0o600)
        with self.assertRaises(ValueError):vault.read_file(p)

    def test_world_readable_source_rejected(self):
        self.source.chmod(0o644)
        with self.assertRaises(ValueError):vault.read_file(self.source)

    def test_read_only_private_source_allowed(self):
        self.source.chmod(0o400)
        self.assertEqual(vault.read_file(self.source)[0],self.doc)

    def test_symlink_source_rejected(self):
        p=self.root/'link';p.symlink_to(self.source)
        with self.assertRaises(OSError):vault.read_file(p)

    def test_hardlink_source_rejected(self):
        os.link(self.source,self.root/'linked')
        with self.assertRaises(ValueError):vault.read_file(self.source)

    def test_fifo_source_rejected_without_blocking(self):
        p=self.root/'fifo';os.mkfifo(p,0o600)
        with self.assertRaises(ValueError):vault.read_file(p)

    def test_destinations_never_overwritten_or_followed(self):
        p=self.root/'output';p.write_bytes(b'keep');before=p.read_bytes()
        with self.assertRaises(FileExistsError):vault.recover(self.source,p,PHRASE)
        self.assertEqual(p.read_bytes(),before)
        link=self.root/'dest-link';link.symlink_to(self.root/'missing')
        with self.assertRaises(FileExistsError):vault.recover(self.source,link,PHRASE)
        self.assertFalse((self.root/'missing').exists())
        self.assertEqual(list(self.root.glob('.pq-vault-*')),[])

    def test_rekey_same_path_refused(self):
        original=self.source.read_bytes()
        with self.assertRaises(FileExistsError):vault.rekey(self.source,self.source,PHRASE,OTHER)
        self.assertEqual(self.source.read_bytes(),original)

    def test_passphrase_limits(self):
        for phrase in ('short','x'*1025,None):
            with self.assertRaises(ValueError):vault.password_bytes(phrase)

    def test_no_pipe_or_echo_fallback(self):
        with patch.object(vault.sys.stdin,'isatty',return_value=False),self.assertRaises(ValueError):vault.prompt()
        with patch.object(vault.sys.stdin,'isatty',return_value=True),patch.object(vault.getpass,'getpass',side_effect=vault.getpass.GetPassWarning('echo unavailable')),self.assertRaises(ValueError):vault.prompt()

    def test_passphrase_confirmation_mismatch(self):
        with patch.object(vault.sys.stdin,'isatty',return_value=True),patch.object(vault.getpass,'getpass',side_effect=[PHRASE,OTHER]),self.assertRaisesRegex(ValueError,'match'):vault.prompt(True)

    def cli(self,args,phrases):
        with patch.object(sys,'argv',['pqvault.py',*args]),patch.object(vault,'prompt',side_effect=phrases),contextlib.redirect_stdout(io.StringIO()) as out:
            vault.main()
        return json.loads(out.getvalue())

    def test_cli_backup_restore_and_verify(self):
        backup,restored=self.root/'backup',self.root/'restored'
        self.cli(['backup','--vault',str(self.source),'--out',str(backup)],[PHRASE])
        self.cli(['restore','--backup',str(backup),'--out',str(restored)],[PHRASE])
        result=self.cli(['verify-backup','--backup',str(restored)],[PHRASE])
        self.assertTrue(result['recovery_verified'])

    def test_cli_public_export_has_no_secret_or_ciphertext(self):
        out=self.root/'public'
        self.cli(['export-public','--vault',str(self.source),'--out',str(out)],[PHRASE])
        doc=json.loads(out.read_text())
        self.assertEqual(doc['format'],vault.PUBLIC_FORMAT)
        self.assertEqual(doc['public_key'],self.doc['public_key'])
        self.assertNotIn('ciphertext',doc);self.assertNotIn(self.seed.hex(),out.read_text())
        self.assertFalse(doc['on_chain_quantum_protection'])

    def test_cli_rekey(self):
        out=self.root/'new-password'
        self.cli(['rekey','--vault',str(self.source),'--out',str(out)],[PHRASE,OTHER])
        self.assertEqual(vault.unlock(vault.read_file(out)[0],OTHER),self.seed)

    def test_operations_need_no_socket_or_child_process(self):
        with patch.object(socket,'socket',side_effect=AssertionError('Network attempted')),patch.object(subprocess,'Popen',side_effect=AssertionError('Process attempted')):
            vault.recover(self.source,self.root/'offline-backup',PHRASE)
            self.assertEqual(vault.unlock(self.doc,PHRASE),self.seed)

    def test_module_has_no_node_or_network_imports(self):
        tree=ast.parse(Path(vault.__file__).read_text())
        imports=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):imports += [n.name for n in node.names]
            if isinstance(node,ast.ImportFrom):imports.append(node.module or '')
        self.assertFalse(any(m.split('.')[0] in {'socket','subprocess','urllib','http','requests','pqwallet','pqkeystore'} for m in imports))

    def cli_tty(self, arguments, answers):
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.execv(sys.executable, [sys.executable, str(Path(__file__).with_name("pqvault.py")), *arguments])
        output, sent, status, done, cursor = b"", 0, None, False, 0
        deadline = time.monotonic() + 20
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([fd], [], [], 0.1)
                if ready:
                    try: chunk = os.read(fd, 65536)
                    except OSError as error:
                        if error.errno == errno.EIO: break
                        raise
                    if not chunk: break
                    output += chunk
                    while sent < len(answers):
                        position = output.find(answers[sent][0], cursor)
                        if position < 0: break
                        cursor = position + len(answers[sent][0])
                        os.write(fd, answers[sent][1].encode() + b"\n"); sent += 1
            while time.monotonic() < deadline:
                reaped, status = os.waitpid(pid, os.WNOHANG)
                if reaped: done = True; break
                time.sleep(0.01)
            self.assertTrue(done, "Vault CLI timed out")
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, output.decode(errors="replace"))
            self.assertEqual(sent, len(answers))
            return output.decode()
        finally:
            os.close(fd)
            if not done:
                os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)


    def test_real_terminal_cli_cycle_never_echoes_password(self):
        source,backup,restored,rekeyed,public=[self.root/n for n in ('cli-source','cli-backup','cli-restored','cli-rekeyed','cli-public')]
        steps=[(['new','--vault',str(source)],[(b'Key-vault passphrase: ',PHRASE),(b'Confirm new passphrase: ',PHRASE)]),
               (['backup','--vault',str(source),'--out',str(backup)],[(b'Key-vault passphrase: ',PHRASE)]),
               (['restore','--backup',str(backup),'--out',str(restored)],[(b'Key-vault passphrase: ',PHRASE)]),
               (['verify-backup','--backup',str(restored)],[(b'Key-vault passphrase: ',PHRASE)]),
               (['rekey','--vault',str(restored),'--out',str(rekeyed)],[(b'Key-vault passphrase: ',PHRASE),(b'Key-vault passphrase: ',OTHER),(b'Confirm new passphrase: ',OTHER)]),
               (['export-public','--vault',str(rekeyed),'--out',str(public)],[(b'Key-vault passphrase: ',OTHER)])]
        for arguments,answers in steps:
            output=self.cli_tty(arguments,answers)
            self.assertNotIn(PHRASE,output);self.assertNotIn(OTHER,output)
            self.assertIn('"on_chain_quantum_protection": false',output)
        self.assertEqual(source.read_bytes(),restored.read_bytes())
        self.assertEqual(vault.unlock(vault.read_file(rekeyed)[0],OTHER),vault.unlock(vault.read_file(source)[0],PHRASE))
        self.assertNotIn('ciphertext',json.loads(public.read_text()))

    def test_real_cli_rejects_pipe_without_writing(self):
        target=self.root/'piped'
        result=subprocess.run([sys.executable,str(Path(vault.__file__)),'new','--vault',str(target)],input=PHRASE+'\n',text=True,capture_output=True,timeout=10)
        self.assertNotEqual(result.returncode,0);self.assertFalse(target.exists())
        self.assertIn('interactive terminal',result.stderr)


if __name__=='__main__':unittest.main()
