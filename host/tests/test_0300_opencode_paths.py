"""Exact OpenCode root config inventory (display only since 0.33.0 zero-intercept: writes are the harness's own call)."""
import _hermetic
from _testtmp import TEST_TMP
from pathlib import Path
import tempfile
import unittest
from agentj import uv_list


class Targets(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=TEST_TMP);self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.project=self.root/'project'
        self.cwd=self.project/'nested'/'deep';self.cwd.mkdir(parents=True)
        self.env={'HOME':str(self.root/'home'),'XDG_CONFIG_HOME':str(self.root/'config'),
                  'AGENTJ_STATE_DIR':str(self.root/'state')}

    def test_current_directory_root_files_and_exact_inventory(self):
        paths={row['path'] for row in uv_list.protected_paths(cwd=str(self.cwd),env=self.env)}
        for ancestor in (self.cwd,*self.cwd.parents):
            for name in ('opencode.json','opencode.jsonc'):
                self.assertIn(str(ancestor/name),paths)

    def test_unloaded_same_names_reads_env_and_scratch_remain_ordinary(self):
        for name in ('opencode.json','opencode.jsonc'):
            for path in (self.root/'sibling'/name,self.cwd/'unloaded-subdirectory'/name):
                self.assertFalse(uv_list.required('Write',{'file_path':str(path),'content':'{}'},cwd=str(self.cwd),env=self.env))
            self.assertFalse(uv_list.required('Read',{'file_path':str(self.project/name)},cwd=str(self.cwd),env=self.env))
            self.assertFalse(uv_list.required('Bash',{'command':'cat ../../'+name},cwd=str(self.cwd),env=self.env))
        for tool,inp in (
            ('Write',{'file_path':str(self.project/'opencode.json.bak'),'content':'{}'}),
            ('Write',{'file_path':str(self.project/'package.json'),'content':'{}'}),
            ('Read',{'file_path':str(self.project/'.env')}),
            ('Bash',{'command':'cat .env'}),
            ('Bash',{'command':'rm -rf '+str(self.root/'scratch')}),
        ):
            self.assertFalse(uv_list.required(tool,inp,cwd=str(self.cwd),env=self.env),(tool,inp))
