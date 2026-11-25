import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from private_child_scope import become_subreaper, children, drain_children


class ChildScopeTests(unittest.TestCase):
    def test_detached_grandchild_reaped(self):
        become_subreaper()
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'child'
            script = '''import os,sys,time
pid=os.fork()
if pid==0:
 os.setsid()
 with open(sys.argv[1],'w') as f: f.write(str(os.getpid()))
 time.sleep(300)
else:
 os._exit(0)
'''
            subprocess.run([sys.executable,'-c',script,str(marker)],check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(children())
            finally:
                drain_children(grace=0.2)
            self.assertEqual(children(), [])
