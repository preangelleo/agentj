"""Hidden .record-* folders that failed attempts left behind: real CLI -> Host -> paired UV, real leftovers."""
import _hermetic  # noqa
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import shutil
import unittest
import test_vr_local_record_residue_1223 as residue
from test_vr_local_record_residue_1223 import files,tree

class Stage(residue.Residue):
    STEP={'feature':7,'patch':12}   # where the search for the publishing step starts; earlier steps are never it

    def stages(self):return sorted(p for p in self.private.glob('.record-*'))
    def backups(self):return sorted((self.private/'record-backups').glob('*')) if (self.private/'record-backups').exists() else []

    def cut(self,step,value=None):
        """SIGKILL the real program right before its N-th disk step; returns what that step was."""
        server=self.hooked('die:'+str(step));self.cli(value or self.value());self.assertEqual(server.wait(timeout=10),-9)
        return (self.root/'died-before').read_text()

    def complete(self,value=None):
        """The folder of an attempt that ended right before it was published (what an older retry left every time)."""
        kind=(value or self.value())['kind']
        for step in range(self.STEP.get(kind,1),40):
            before=set(self.stages());at=self.cut(step,value);shutil.rmtree(self.root/'state');[keep]=set(self.stages())-before or {None}
            if at.startswith('_rename_exclusive:'):break
            if keep:shutil.rmtree(keep)
        self.STEP[kind]=step;self.assertTrue((keep/'record.json').is_file());return keep

    def clone(self,source,digit):
        copy=self.private/('.record-'+digit*24);shutil.copytree(source,copy);copy.chmod(0o700);return copy

    def test_every_leftover_of_older_retries_moves_to_the_same_backup_place(self):
        left=self.legacy();first=self.clone(self.private/'features/f1','a');second=self.clone(self.private/'features/f1','0')
        self.start();out=self.recorded();self.stop()
        self.assertEqual((self.stages(),self.ids()),([],['f1']))
        self.assertEqual([files(b) for b in self.backups()],[left]*3)
        self.assertEqual(sorted(out['residue_backups']),[str(b) for b in self.backups()]);self.assertNotIn('residue_kept',out)
        self.assertEqual({r['name'] for r in self.log() if r['ev']=='local_record_residue_moved'},{'record-backups/'+b.name for b in self.backups()})
        # Nothing is reported twice, and a later record has nothing to do.
        self.start();again=self.recorded();self.stop();self.assertEqual(again['id'],'f2')
        self.assertFalse({'residue_backups','residue_kept'}&set(again));self.assertEqual(len(self.backups()),3)

    def test_a_folder_the_program_really_left_moves_for_features_and_patches(self):
        for value in (self.value(),self.patch()):
            with self.subTest(value.get('kind')):
                self.reset_record();stage=self.complete(value);left=files(stage)
                self.start();out=self.recorded({**self.value(),'description':'Another skill note'});self.stop()   # not even the same request
                self.assertEqual((self.stages(),[files(b) for b in self.backups()],out['residue_backups']),([],[left],[str(b) for b in self.backups()]))

    def test_an_attempt_cut_short_moves_when_the_same_request_succeeds(self):
        self.complete();[stage]=self.stages();(stage/'record.json').unlink()
        readme=stage/'README.md';readme.write_bytes(readme.read_bytes()[:20]);empty=self.private/('.record-'+'b'*24);empty.mkdir(mode=0o700)
        self.start();out=self.recorded();self.stop();self.assertEqual(self.stages(),[]);self.assertEqual(len(out['residue_backups']),2)

    def test_anything_not_provably_ours_stays_and_is_named(self):
        self.legacy();source=self.private/'features/f1';changed={}
        def make(digit,change):
            copy=self.clone(source,digit);change(copy);changed[copy.name]=copy
        def edit(name,text):return lambda p:(p/name).write_text(text)
        def row(**more):
            def change(p):
                data={**json.loads((p/'record.json').read_text()),**more};(p/'record.json').write_bytes(json.dumps(data,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()+b'\n')
            return change
        make('1',edit('notes.md','mine\n'));make('2',edit('README.md','mine\n'));make('3',row(owner='kept'));make('4',lambda p:(p/'link').symlink_to(self.root/'feature'))
        make('5',lambda p:p.chmod(0o755));make('6',lambda p:((p/'record.json').unlink(),(p/'README.md').write_text('mine\n')))
        make('7',lambda p:(p/'binary').write_bytes(b'\x00\xff'));make('8',lambda p:(p/'README.md').unlink())
        link=self.private/('.record-'+'9'*24);link.symlink_to(self.root/'feature');changed[link.name]=link
        odd=self.private/'.record-mine';odd.mkdir();(odd/'notes.md').write_text('mine\n')
        before={name:tree(path) for name,path in changed.items()};inode={name:path.lstat().st_ino for name,path in changed.items()}
        self.start();out=self.recorded();self.stop()
        self.assertEqual({Path(k['path']).name for k in out['residue_kept']},set(changed));self.assertLessEqual({k['reason'] for k in out['residue_kept']},{'different_content','unreadable_content'})
        self.assertIn('没有动',out['residue_help']);self.assertIn('not touched',out['residue_help'])
        self.assertEqual({name:tree(path) for name,path in changed.items()},before);self.assertEqual({name:path.lstat().st_ino for name,path in changed.items()},inode)
        self.assertEqual((odd/'notes.md').read_text(),'mine\n');self.assertEqual(len(self.backups()),1)   # only the f1 placeholder

    def test_a_record_running_in_another_instance_keeps_its_folder(self):
        stage=self.complete();other=self.root/'.local/state/agentj-2';other.mkdir(parents=True)
        for leaf in ('host_x25519.key','config.json'):(other/leaf).write_text('{}')
        with open(other/'local-patches.lock','w') as lock:   # all an older host holds while it records
            fcntl.flock(lock,fcntl.LOCK_EX);self.start();out=self.recorded()
            self.assertEqual(out['residue_kept'],[{'path':str(stage),'reason':'in_use'}]);self.assertTrue(stage.is_dir())
        out=self.recorded();self.stop();self.assertEqual(len(out['residue_backups']),1);self.assertEqual(self.stages(),[])

    def test_the_folder_of_a_running_record_is_never_moved(self):
        self.complete();[old]=self.stages();server=self.hooked('pause')
        try:
            with ThreadPoolExecutor(1) as pool:
                try:
                    first=pool.submit(self.cli,self.value());self.until(lambda:(self.root/'paused').exists() or first.done(),'nothing was published')
                    self.assertFalse(first.done());self.assertTrue(old.is_dir())   # not before the record is complete
                finally:(self.root/'resume').touch()
                p,out=first.result();self.assertEqual((p.returncode,len(out['residue_backups'])),(0,1),p.stdout+p.stderr)
        finally:server.kill();server.wait()

    def test_a_failing_move_never_spoils_the_finished_record(self):
        stage=self.complete();(self.private/'record-backups').write_text('a file of mine\n')
        self.start();out=self.recorded();self.stop();self.assertEqual((out['id'],self.ids()),('f1',['f1']))
        self.assertEqual(out['residue_kept'],[{'path':str(stage),'reason':'move_failed'}]);self.assertEqual((self.private/'record-backups').read_text(),'a file of mine\n')

    def test_power_cut_while_moving_loses_nothing_and_is_still_reported(self):
        self.complete();left=files(self.stages()[0]);shutil.copytree(self.private,self.root/'original',symlinks=True);seen=[]
        begin=None
        for step in range(self.STEP['feature'],60):
            self.reset_record();shutil.copytree(self.root/'original',self.private);(self.root/'died-before').unlink(missing_ok=True)
            server=self.hooked('die:'+str(step));p,out=self.cli(self.value())
            if p.returncode==0:break
            self.assertEqual(server.wait(timeout=10),-9);at=(self.root/'died-before').read_text()
            if at=='_rename_exclusive:MANIFEST.json':begin=step
            if begin is None or step<=begin:continue
            seen.append(at)
            with self.subTest(step=step,before=at):
                self.start();out=self.recorded();self.stop();self.assertEqual((out['id'],self.stages()),('f2',[]))
                self.assertEqual([files(b) for b in self.backups()],[left])
                told={Path(b).name for b in out.get('residue_backups',[])}|{Path(r['name']).name for r in self.log() if r['ev']=='local_record_residue_moved'}
                self.assertEqual(told,{b.name for b in self.backups()})
        self.assertEqual(sum(s.startswith('_rename_exclusive:record-') for s in seen),1);self.assertIn('log',seen);self.assertEqual(seen[-1],'reply')

for _name in tuple(n for n in dir(residue.Residue) if n.startswith('test_')):setattr(Stage,_name,None)

if __name__=='__main__':unittest.main()
