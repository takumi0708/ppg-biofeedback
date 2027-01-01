"""No GitHub access required: simulate updates against a local Git repository."""
import tempfile
from pathlib import Path
import subprocess
import unittest
from launcher import Updater

class UpdateTests(unittest.TestCase):
    def test_update_offline_and_failed_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"installed";root.mkdir()
            (root/"requirements.txt").write_text("# no external dependencies\n")
            (root/"main.py").write_text("app = object()\n")
            (root/"data").mkdir()
            config=root/"data"/"config.json";config.write_text('{"personal":true}')
            repo=Path(tmp)/"repository";repo.mkdir()
            def git(*args):
                return subprocess.check_output(["git","-C",str(repo),*args],text=True).strip()
            git("init","-b","main")
            git("config","user.email","test@example.invalid");git("config","user.name","Still tests")
            (repo/"requirements.txt").write_text((root/"requirements.txt").read_text())
            (repo/"main.py").write_text("app = object()\n")
            git("add",".");git("commit","-m","first")
            sha1=git("rev-parse","HEAD")
            updater=Updater(root,remote=str(repo))
            source,py,sha=updater.prepare()
            self.assertEqual(sha,sha1);self.assertNotEqual(source,root)
            self.assertEqual(config.read_text(),'{"personal":true}')
            (repo/"main.py").write_text("app = object()\nversion = 2\n")
            git("add",".");git("commit","-m","second")
            sha2=git("rev-parse","HEAD")
            source,py,sha=updater.prepare()
            self.assertEqual(sha,sha2)
            self.assertIn("version = 2",(source/"main.py").read_text())
            self.assertEqual(updater.prepare(offline=True)[2],sha2)
            (repo/"main.py").write_text("raise RuntimeError('bad update')\n")
            git("add",".");git("commit","-m","broken")
            self.assertEqual(updater.prepare()[2],sha2)
            updater.remote=str(Path(tmp)/"missing")
            self.assertEqual(updater.prepare()[2],sha2)
            self.assertEqual(config.read_text(),'{"personal":true}')
            self.assertEqual((root/"main.py").read_text(),"app = object()\n")

if __name__=="__main__":unittest.main()
