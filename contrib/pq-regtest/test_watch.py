"""Public-only watch CLI routing; native persistence is tested by test_node --watch."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch, Mock
import pqwallet


class WatchCLITests(unittest.TestCase):
    def invoke(self, command, rescan=False, bad=False):
        address = pqwallet.address_for(bytes(pqwallet.PK_SIZE))
        if bad:
            address += "x"
        argv = ["pqwallet.py", "--datadir", "/disposable", command, "--address", address]
        if rescan:
            argv.append("--rescan")
        rpc = Mock()
        rpc.call.return_value = {"watched": True, "spendable": False}
        with patch("sys.argv", argv), patch.object(pqwallet, "RPC", return_value=rpc) as factory, \
             patch.object(pqwallet, "Crypto", side_effect=AssertionError("Public tracking must not load signing library")), \
             patch.object(pqwallet, "prompt_passphrase", side_effect=AssertionError("Public tracking must not unlock keys")), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            if bad:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    pqwallet.main()
                factory.assert_not_called()
                return
            pqwallet.main()
            self.assertFalse(json.loads(output.getvalue())["spendable"])
        action = ("rescan" if rescan else "import") if command == "watch" else "status"
        rpc.call.assert_called_once_with("pqwatch", address, action)

    def test_import_public_address(self): self.invoke("watch")
    def test_explicit_rescan(self): self.invoke("watch", rescan=True)
    def test_balance_does_not_import(self): self.invoke("balance")
    def test_invalid_import_never_reaches_rpc(self): self.invoke("watch", bad=True)
    def test_invalid_balance_never_reaches_rpc(self): self.invoke("balance", bad=True)


if __name__ == "__main__": unittest.main()
