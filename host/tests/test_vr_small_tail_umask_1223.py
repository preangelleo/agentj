"""umask 002 (the default of some distributions): real CLI -> Host -> paired UV, and what the program itself creates."""
import _hermetic  # noqa
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import unittest
import test_p0308_local_relink as relink

SKILL={'SKILL.md':b'---\nname: owner-tool\ndescription: Example\n---\nBody\n','scripts/run.py':b'value = 1\n'}

class Umask(relink.Relink):
    def setUp(self):
        old=os.umask(0o022);self.addCleanup(os.umask,old)
        super().setUp();os.umask(0o002)   # the owner's own folders above are 0755; everything from here on is 002

    def loose(self,path):
        return {str(p.relative_to(self.root)):oct(p.lstat().st_mode&0o777) for p in (path,*path.rglob('*'))
                if not p.is_symlink() and p.lstat().st_mode&0o022}

    def recorded(self,value=None):
        p,out=self.cli(value or self.value());self.assertEqual((p.returncode,out.get('error')),(0,None),p.stdout+p.stderr);return out

    def test_skill_folder_created_by_the_program_can_be_relinked(self):
        from agentj import personalize
        shutil.rmtree(self.root/'.agents');personalize.ensure(home=self.root,force=True)
        self.start();self.recorded();p,out=self.relink()
        self.assertEqual((p.returncode,out.get('status')),(0,'linked'),p.stdout+p.stderr)
        for base in personalize.HARNESS_DIRS:
            for part in ((self.root/base),(self.root/base).parent):self.assertEqual(part.stat().st_mode&0o022,0,part)

    def test_skill_created_by_the_wizard_can_be_recorded(self):
        from agentj import wizard
        wizard.place(self.root/'work',{'.agents/skills/owner-tool/'+k:v for k,v in SKILL.items()},'test')
        source=self.root/'work/.agents/skills/owner-tool'
        self.start();self.assertEqual(self.recorded({**self.value(),'source':str(source)})['id'],'f1')
        self.assertEqual(self.loose(self.root/'work/.agents'),{})

    def test_a_workspace_made_under_002_is_private_and_reusable(self):
        self.start();self.assertEqual([self.recorded()['id'],self.recorded()['id']],['f1','f2'])
        self.assertEqual(self.loose(self.root/'.agentj-local'),{})

    def test_package_installers_leave_no_group_writable_tree(self):
        from agentj import auto_update
        tool=self.root/'bin/pipx';tool.parent.mkdir(mode=0o755)
        tool.write_text('#!/bin/sh\nmkdir -p "$OUT/lib" && echo x > "$OUT/lib/a.py"\n');tool.chmod(0o755)
        for number,argv in enumerate(([str(tool),'install','--force','x.whl'],[str(tool),'-m','pip','install','x.whl'],
                                      [str(tool),'pip','install','--python','p','x.whl'])):
            with self.subTest(argv=argv[1:]):
                out=self.root/('tree-'+str(number))
                self.assertEqual(auto_update.quiet(argv,env={**os.environ,'OUT':str(out)}).returncode,0)
                self.assertEqual(self.loose(out),{})

    def test_owner_folder_is_still_refused_and_the_named_fix_works(self):
        def patch():return relink.Relink.__mro__[1].value(self)
        def chmod(path,mode):(self.root/path).chmod(mode)
        def tree(path):
            for p in ((self.root/path),*(self.root/path).rglob('*')):p.chmod(0o775 if p.is_dir() else 0o664)
        def home():chmod('.',0o775)
        def workspace():(self.root/'.agentj-local').mkdir(mode=0o755)
        cases=(('feature',lambda:tree('feature'),self.value,'unsafe_directory',''),
               ('baseline',lambda:tree('baseline'),patch,'unsafe_directory',''),
               ('install',lambda:tree('install'),patch,'unsafe_directory',''),
               ('home',home,self.value,'unsafe_directory',''),
               ('workspace',workspace,self.value,'unsafe_workspace','.agentj-local'),
               ('only a file',lambda:chmod('feature/run.py',0o664),self.value,'unsafe_file','feature/run.py'),
               ('only a baseline file',lambda:chmod('baseline/example.py',0o664),patch,'unsafe_file','baseline/example.py'))
        for name,loosen,value,error,place in cases:
            with self.subTest(name):
                self.stop();shutil.rmtree(self.root/'state',ignore_errors=True);shutil.rmtree(self.root/'.agentj-local',ignore_errors=True)
                loosen();self.start();p,out=self.cli(value())
                self.assertEqual((p.returncode,out['error']),(2,error))
                path=self.root/(place or {'home':'.'}.get(name,name));self.assertEqual(out['path'],str(path))
                self.assertIn('retry',out['help']);self.assertIn('重试',out['help']);self.assertIn(shlex.quote(str(path if error!='unsafe_file' else path.parent)),out['fix'])
                self.assertFalse((self.root/'cards.json').exists())   # still refused before any approval
                self.assertEqual('-R' in out['fix'],name not in ('home','workspace'))   # never recursive on the home folder
                self.assertEqual(subprocess.run(out['fix'],shell=True).returncode,0);self.recorded(value());(self.root/'cards.json').unlink()

    def test_owner_skill_folder_is_named_by_relink(self):
        self.start();self.recorded();(self.root/'.agents/skills').chmod(0o775);p,out=self.relink()
        self.assertEqual((p.returncode,out['error'],out['path']),(2,'unsafe_directory',str(self.root/'.agents/skills')))
        self.assertEqual(subprocess.run(out['fix'],shell=True).returncode,0);p,out=self.relink();self.assertEqual(out['status'],'linked')

for _name in tuple(n for n in dir(relink.Relink) if n.startswith('test_')):setattr(Umask,_name,None)

if __name__=='__main__':unittest.main()
