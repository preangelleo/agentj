"""What an older version's false record_recovery_required left behind: real CLI -> Host -> paired UV, real residue."""
import _hermetic  # noqa
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
import test_p0308_local_relink as relink

SERVER=Path(__file__).with_name('_vr_local_record_residue_server.py')

def tree(path):
    """Every name with its type, inode and bytes: equal trees mean nothing was touched."""
    out={}
    for p in sorted(path.rglob('*')):
        info=p.lstat();out[str(p.relative_to(path))]=(info.st_mode,info.st_ino,p.read_bytes() if p.is_file() and not p.is_symlink() else None)
    return out

def files(path):
    return {str(p.relative_to(path)):p.read_bytes() for p in path.rglob('*') if p.is_file()}

class Residue(relink.Relink):
    def setUp(self):
        old=os.umask(0o022);self.addCleanup(os.umask,old)
        super().setUp();self.private=self.root/'.agentj-local'

    def hooked(self,hook,state=None):
        env={**self.env,'RESIDUE_STATE':str(state)} if state else self.env
        server=subprocess.Popen([sys.executable,str(SERVER),str(self.root),'allow',hook],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        def end():
            if server.poll() is None:server.kill()
            server.communicate()
        self.addCleanup(end)
        if server.stdout.readline().strip()!='READY':self.fail(server.stderr.read())
        return server

    def legacy(self,value=None,name='features/f1'):
        """The real program publishes the record and stops before the manifest: what the false report left on disk."""
        self.start('slow_revoke');p,out=self.cli(value or self.value());self.stop();self.slow()
        self.assertEqual(out['error'],'record_recovery_required');self.assertTrue((self.private/name/'record.json').is_file())
        # The next server pairs a new phone; the workspace is all that survives.
        shutil.rmtree(self.root/'state')
        return files(self.private/name)

    def patch(self):
        return {**relink.Relink.__mro__[1].value(self)}

    def ids(self,kind='features'):
        return [r['id'] for r in json.loads((self.private/'MANIFEST.json').read_text())[kind]]

    def recorded(self,value=None):
        p,out=self.cli(value or self.value());self.assertEqual((p.returncode,out.get('error')),(0,None),p.stdout+p.stderr);return out

    def recovers(self,left,value=None,name='f1',kind='features'):
        self.start();out=self.recorded(value);self.stop()
        self.assertEqual(out['id'],name);self.assertIn(name,self.ids(kind))
        [backup]=map(Path,out['residue_backups']);self.assertEqual(backup.parent,self.private/'record-backups')
        self.assertEqual(files(backup),left)
        moved=[r for r in self.log() if r['ev']=='local_record_residue_moved'];self.assertEqual([r['name'] for r in moved],['record-backups/'+backup.name])

    def log(self,state='state'):
        from agentj.state import State
        return [json.loads(line) for line in State(self.root/state).log_path.read_text().splitlines()]

    def test_bare_placeholder_is_backed_up_and_the_same_request_completes(self):
        left=self.legacy();self.recovers(left)
        self.start();self.assertNotIn('residue_backups',self.recorded());self.stop();self.assertEqual(self.ids(),['f1','f2'])

    def test_bare_placeholder_recovers_after_the_source_was_edited(self):
        left=self.legacy();(self.root/'feature/run.py').write_text('print("edited since")\n');self.recovers(left)

    def test_bare_placeholder_beside_registered_records_and_for_patches(self):
        self.start();self.register();self.stop();shutil.rmtree(self.root/'state')
        old=(self.private/'features/f1').stat().st_ino
        left=self.legacy(name='features/f2');self.recovers(left,name='f2');self.assertEqual(self.ids(),['f1','f2'])
        self.assertEqual((self.private/'features/f1').stat().st_ino,old);shutil.rmtree(self.root/'state')
        left=self.legacy(self.patch(),'patches/p1');self.recovers(left,self.patch(),'p1','patches')

    def test_empty_placeholder_is_backed_up(self):
        (self.private/'features/f1').mkdir(parents=True);self.private.chmod(0o700);self.recovers({})

    def test_the_same_request_is_recognised_after_the_program_moved(self):
        from agentj.local_record import asked
        def row(root,entry):return {'kind':'symlink','path':'/s','install_root':root,'entry':root+entry,'runtime_version':root}
        self.assertEqual(asked(row('/old','/a/tool')),asked(row('/new','/a/tool')))
        self.assertNotEqual(asked(row('/old','/a/tool')),asked(row('/new','/b/tool')))

    def kept(self,reason,value=None,name='features/f1'):
        before=tree(self.private);self.start();p,out=self.cli(value or self.value());self.stop()
        self.assertNotEqual(p.returncode,0);self.assertEqual((out['error'],out.get('reason')),('record_residue_kept',reason))
        self.assertEqual(out['residue'],str(self.private/name));self.assertIn('不要删除',out['help']);self.assertIn('do not delete',out['help'])
        self.assertEqual(tree(self.private),before)

    def test_residue_with_owner_content_is_reported_and_never_touched(self):
        slot=self.private/'features/f1'
        def notes():(slot/'notes.md').write_text('mine\n')
        def edited():(slot/'README.md').write_text((slot/'README.md').read_text()+'my remark\n')
        def record():
            row=json.loads((slot/'record.json').read_text());row['owner']='kept';(slot/'record.json').write_text(json.dumps(row))
        def no_record():(slot/'record.json').unlink()
        def link():(slot/'link').symlink_to(self.root/'feature')
        def closed():(slot/'binary').write_bytes(b'\x00\xff')
        def plain():shutil.rmtree(slot);slot.write_text('a file of mine\n')
        for change,reason in ((notes,'different_content'),(edited,'different_content'),(record,'different_content'),(no_record,'different_content'),
                              (link,'unreadable_content'),(closed,'unreadable_content'),(plain,'unreadable_content')):
            with self.subTest(change=change.__name__):
                self.reset_record();self.legacy();change();self.kept(reason)
        # The advice works: put it somewhere of your own, then the same request completes.
        slot.rename(self.root/'mine');self.start();self.assertEqual(self.recorded()['id'],'f1');self.assertEqual((self.root/'mine').read_text(),'a file of mine\n')

    def test_residue_of_another_request_waits_for_that_request(self):
        left=self.legacy();other={**self.value(),'description':'Another skill note'};self.kept('different_content',other)
        self.recovers(left);self.start();self.assertEqual(self.recorded(other)['id'],'f2')

    def test_patch_residue_with_the_only_copy_of_an_older_change_is_kept(self):
        self.legacy(self.patch(),'patches/p1');(self.root/'install/example.py').write_text('value = 3\n')
        self.kept('different_content',self.patch(),'patches/p1')

    def test_residue_that_contradicts_the_manifest_is_kept(self):
        self.start();self.register();self.recorded();self.stop();manifest=self.private/'MANIFEST.json';data=json.loads(manifest.read_text())
        data['features']=data['features'][1:];manifest.write_text(json.dumps(data));self.kept('manifest_mismatch')
        manifest.rename(self.root/'lost-manifest');self.kept('manifest_mismatch')

    def until(self,condition,what):
        end=time.monotonic()+10
        while not condition():
            if time.monotonic()>end:self.fail(what)
            time.sleep(.01)

    def test_placeholder_of_a_running_operation_is_never_touched(self):
        slot=self.private/'features/f1'
        for second in ('state','state-two'):  # the same host, then another host sharing this home
            with self.subTest(second=second):
                self.reset_record()
                for leaf in ('paused','resume','waiting'):(self.root/leaf).unlink(missing_ok=True)
                servers=[self.hooked('pause')]
                if second!='state':servers.append(self.hooked('none',self.root/second))
                try:
                    with ThreadPoolExecutor(2) as pool:
                        try:
                            first=pool.submit(self.cli,self.value());self.until(lambda:(self.root/'paused').exists() or first.done(),'the first record was not published')
                            self.assertFalse(first.done());before=tree(self.private);inode=slot.stat().st_ino
                            env=self.env;self.env={**env,'AGENTJ_STATE_DIR':str(self.root/second)}
                            other=pool.submit(self.cli,self.value());self.until(lambda:(self.root/'waiting').exists() or other.done(),'the second request never arrived')
                            self.assertFalse(other.done(),other.done() and other.result()[1]);self.assertEqual(tree(self.private),before)
                        finally:(self.root/'resume').touch()
                        p,out=first.result();self.assertEqual((p.returncode,out.get('id')),(0,'f1'),p.stdout+p.stderr);self.assertNotIn('residue_backups',out)
                        p,out=other.result();self.assertIn(out['error'],('source_changed','context_changed'))
                    self.assertEqual(slot.stat().st_ino,inode);self.assertFalse((self.private/'record-backups').exists());self.assertEqual(self.ids(),['f1'])
                    self.assertEqual(self.recorded()['id'],'f2')
                finally:
                    self.env=env
                    for server in servers:server.kill();server.wait()

    def test_power_cut_before_every_step_of_the_recovery_still_completes_and_loses_nothing(self):
        left=self.legacy();loose={k:v for k,v in files(self.private).items() if not k.startswith('features/')}
        shutil.copytree(self.private,self.root/'original');died=[]
        for number in range(1,100):
            self.reset_record();shutil.copytree(self.root/'original',self.private);(self.root/'died-before').unlink(missing_ok=True)
            server=self.hooked('die:'+str(number));p,out=self.cli(self.value())
            if p.returncode==0:break  # fewer steps than this number: every one has been cut
            self.assertEqual(server.wait(timeout=10),-9,p.stdout+p.stderr);died.append((self.root/'died-before').read_text())
            with self.subTest(number=number,before=died[-1]):
                self.start();out=self.recorded();self.stop();ids=self.ids()
                # Cut after the manifest was in place: that record is complete, so repeating the request adds one.
                complete=out['id']=='f2';self.assertEqual(ids,['f1','f2'] if complete else ['f1'])
                backups=list((self.private/'record-backups').iterdir());self.assertIn(left,[files(b) for b in backups])
                told=[Path(b).name for b in out.get('residue_backups',[])]+[Path(r['name']).name for r in self.log() if r['ev']=='local_record_residue_moved']
                self.assertEqual(set(told),{b.name for b in backups})
                now=files(self.private);self.assertEqual({k:now.get(k) for k in loose},loose)
        else:self.fail('the recovery never completed')
        self.assertEqual(died[-1],'reply');self.assertIn('log',died);self.assertIn('_rename_exclusive:f1',died);self.assertIn('_rename_exclusive:MANIFEST.json',died)
        self.assertEqual(sum(n.startswith('_rename_exclusive:f1-') for n in died),1)

for _name in tuple(n for n in dir(relink.Relink) if n.startswith('test_')):setattr(Residue,_name,None)

if __name__=='__main__':unittest.main()
