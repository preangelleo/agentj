"""Actual CLI -> Host paired UV -> typed owner skill link -> existing global discovery."""
import _hermetic  # noqa
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from test_p0308_local_record import Record as BaseRecord

class Relink(BaseRecord):
    # Reuse fixture helpers only; do not rerun already-qualified Record methods.
    def setUp(self):
        super().setUp();self.env.update(CODEX_HOME=str(self.root/'codex'),CLAUDE_CONFIG_DIR=str(self.root/'claude'),
                                      XDG_STATE_HOME=str(self.root/'xdg'),XDG_DATA_HOME=str(self.root/'data'))
        (self.root/'.agents/skills').mkdir(parents=True)
        (self.root/'feature/SKILL.md').write_text('---\nname: owner-tool\ndescription: Owner test skill\n---\n# Owner tool\nInspect the requested local text.\n')
    def value(self):
        return {'kind':'feature','source':str(self.root/'feature'),'entry_kind':'harness_skill','harness':'codex','skill_name':'owner-tool',
                'description':'Owner skill','validation':'Check discovery; functionality still needs owner verification','rollback':'Remove only the exact approved link after inspection'}
    def start(self,mode='allow'):
        from unittest.mock import patch
        helper=Path(__file__).with_name('_p0308_local_relink_server.py')
        with patch('test_p0308_local_record.HERE',helper.parent):
            self._start_custom(mode,helper)
    def _start_custom(self,mode,helper):
        import subprocess
        self.server=subprocess.Popen([sys.executable,str(helper),str(self.root),mode],env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.addCleanup(self.stop)
        while True:
            line=self.server.stdout.readline()
            if line.strip()=='READY':break
            if not line:self.fail(self.server.stderr.read())
    def relink(self,tty=True):
        import fcntl,pty,subprocess,termios
        master,slave=pty.openpty()
        def terminal():os.setsid();fcntl.ioctl(0,termios.TIOCSCTTY,0)
        try:
            p=subprocess.run([sys.executable,'-m','agentj.cli','local','relink','f1','--json'],env=self.env,
                stdin=slave if tty else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                preexec_fn=terminal if tty else None,timeout=120)
            return p,json.loads(p.stdout) if p.stdout.strip() else {}
        finally:os.close(master);os.close(slave)
    def register(self):
        p,out=self.cli(self.value());self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(out['id'],'f1');(self.root/'arm-relink').touch()
    def test_typed_record_then_uv_link_and_existing_global_discovery(self):
        self.start();self.register();p,out=self.relink();self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(out['status'],'linked');self.assertFalse(out['functional_verified'])
        target=self.root/'.agents/skills/owner-tool';self.assertTrue(target.is_symlink());self.assertEqual(target.resolve(),self.root/'feature')
        from unittest.mock import patch
        from agentj import workflows
        with patch.dict(os.environ,{'HOME':str(self.root),'CODEX_HOME':str(self.root/'codex')}):
            found=next(s for s in workflows.common_skills('codex')[0] if s['name']=='owner-tool')
        self.assertEqual(found['scope'],'global')
        count=len(json.loads((self.root/'cards.json').read_text()));old=target.lstat().st_ino
        p,out=self.relink();self.assertEqual(out['status'],'already_present');self.assertFalse(out['modified'])
        self.assertEqual(target.lstat().st_ino,old);self.assertEqual(len(json.loads((self.root/'cards.json').read_text())),count)
        receipts=list((self.root/'state').glob('local-relink-*.json'));self.assertEqual(len(receipts),2)
        from agentj.state import State
        from agentj import local_relink,wire
        states=[]
        for file in receipts:
            envelope=json.loads(file.read_text());body=wire.unb64u(envelope['payload'])
            State(self.root/'state').signing_key().public_key().verify(wire.unb64u(envelope['signature']),local_relink.DOMAIN+body)
            states.append(json.loads(body)['status'])
        self.assertEqual(set(states),{'prepared','linked'})
    def slow(self):
        """The slowed step really ran in this server (so the case cannot pass by never being exercised)."""
        proof=self.root/'slow-proof';self.assertTrue(proof.exists(),'the slowed step was not reached');proof.unlink()

    def test_busy_computer_that_outlasts_the_approval_window_still_records(self):
        # The approval window limits when work may start, not how long the disk work may take.
        for mode in ('slow_record_stage','slow_record_publish'):
            with self.subTest(mode=mode):
                self.reset_record()
                try:
                    self.start(mode);p,out=self.cli(self.value());self.slow()
                    self.assertEqual((p.returncode,out.get('error')),(0,None),p.stdout+p.stderr);self.assertEqual(out['id'],'f1')
                    rows=json.loads((self.root/'.agentj-local/MANIFEST.json').read_text())['features']
                    self.assertEqual([r['id'] for r in rows],['f1'])
                finally:self.stop()

    def test_busy_computer_that_outlasts_the_approval_window_still_relinks(self):
        for mode in ('slow_relink_check','slow_relink_link'):
            with self.subTest(mode=mode):
                self.reset_record();target=self.root/'.agents/skills/owner-tool'
                try:
                    self.start();self.register();self.stop();self.start(mode);p,out=self.relink();self.slow()
                    self.assertEqual((p.returncode,out.get('error')),(0,None),p.stdout+p.stderr);self.assertEqual(out['status'],'linked')
                    self.assertEqual(target.resolve(),self.root/'feature')
                    self.assertEqual(len(list((self.root/'state').glob('local-relink-*.json'))),2)
                finally:
                    self.stop()
                    if target.is_symlink():target.unlink()

    def test_approval_that_waited_too_long_before_work_starts_writes_nothing(self):
        self.start('stale_approval');p,out=self.cli(self.value());self.slow()
        self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'context_changed')
        self.assertFalse((self.root/'.agentj-local').exists());self.stop()
        self.start();self.register();self.stop();self.start('stale_approval');p,out=self.relink();self.slow()
        self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'relink_context_changed')
        self.assertFalse(os.path.lexists(self.root/'.agents/skills/owner-tool'))
        self.assertEqual(list((self.root/'state').glob('local-relink-*.json')),[])

    def test_real_record_damage_or_lost_authority_on_a_busy_computer_still_reports_recovery(self):
        private=self.root/'.agentj-local'
        self.start();self.register();self.stop();original=(private/'MANIFEST.json').read_bytes()
        self.start('slow_manifest_swap');p,out=self.cli(self.value());self.slow()
        self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'record_recovery_required')
        proof=json.loads((self.root/'race-proof.json').read_text())
        self.assertEqual((private/proof['path']).read_bytes(),b'unknown recovery marker')
        self.assertEqual((private/'retained-old-manifest').read_bytes(),original)
        self.reset_record();self.start('slow_revoke');p,out=self.cli(self.value());self.slow()
        self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'record_recovery_required')
        self.assertFalse((private/'MANIFEST.json').exists());self.assertTrue((private/'features/f1/record.json').exists())

    # A record that was cut off after its folder was published and before the manifest row was written.
    def interrupt(self,value=None):
        self.start('power_cut');p,out=self.cli(value or self.value());self.stop();self.assertNotEqual(p.returncode,0)
    def private_tree(self):
        out={}
        for path in sorted((self.root/'.agentj-local').rglob('*')):
            out[str(path.relative_to(self.root))]=(path.lstat().st_ino,os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None)
        return out
    def refused_untouched(self,error,*words,value=None):
        before=self.private_tree();p,out=self.cli(value or self.value())
        self.assertNotEqual(p.returncode,0,p.stdout);self.assertEqual(out['error'],error,p.stdout)
        for word in words:self.assertIn(word,out['message'])
        self.assertNotIn(str(self.root),out['message']);self.assertEqual(self.private_tree(),before)

    def test_recording_again_completes_an_identical_leftover(self):
        private=self.root/'.agentj-local';feature=self.value();patch=super().value()
        for case,contract,kind,name in (('first',feature,'features','f1'),('after_another',feature,'features','f2'),('patch',patch,'patches','p1')):
            with self.subTest(case=case):
                self.reset_record()
                if case=='after_another':self.start('patient');self.register();self.stop()
                self.interrupt(contract);left=private/kind/name;self.assertTrue((left/'record.json').is_file())
                rows=json.loads((private/'MANIFEST.json').read_text())[kind] if case=='after_another' else []
                before={k:v for k,v in self.private_tree().items() if not k.endswith('MANIFEST.json')}
                self.start('patient');p,out=self.cli(contract)
                self.assertEqual((p.returncode,out.get('id')),(0,name),p.stdout+p.stderr)
                now=json.loads((private/'MANIFEST.json').read_text())[kind]
                self.assertEqual(now[:-1],rows);self.assertEqual(now[-1]['id'],name)
                self.assertEqual({k:v for k,v in self.private_tree().items() if k in before},before,'existing objects were touched')
                self.assertFalse(list(private.glob('.record-*')))
                # The number is really released: the next record gets the next one.
                p,out=self.cli(contract);self.assertEqual((p.returncode,out.get('id')),(0,name[0]+str(int(name[1:])+1)),p.stdout+p.stderr)
                self.stop()
        self.reset_record();self.interrupt();self.start('patient');self.register();p,out=self.relink()
        self.assertEqual(out.get('status'),'linked',p.stdout+p.stderr)

    def test_a_different_leftover_is_kept_and_explained_until_the_owner_moves_it(self):
        self.interrupt();left=self.root/'.agentj-local/features/f1';kept=self.root/'kept';shutil.copytree(left,kept)
        readme=(kept/'README.md').read_bytes()
        self.start('patient');where='~/.agentj-local/features/f1'
        def one_byte():(left/'README.md').write_bytes(readme[:-2]+b'X\n')
        def extra_file():(left/'mine.txt').write_text('owner notes')
        def extra_folder():(left/'mine').mkdir(mode=0o700)
        def missing_file():(left/'README.md').unlink()
        for change in (one_byte,extra_file,extra_folder,missing_file):
            with self.subTest(change=change.__name__):
                change();self.refused_untouched('record_leftover_conflict',where,'不一样','移到')
                shutil.rmtree(left);shutil.copytree(kept,left)
        with self.subTest(change='another item'):
            other={**self.value(),'description':'Another item'};self.refused_untouched('record_leftover_conflict',where,'不一样','移到',value=other)
        self.stop();self.start('newer_version')
        with self.subTest(change='recorded by an older version'):
            self.refused_untouched('record_leftover_conflict',where,'另一个 Agent J 版本','移到')
        left.rename(self.root/'moved-away');p,out=self.cli(self.value())
        self.assertEqual((p.returncode,out.get('id')),(0,'f1'),p.stdout+p.stderr)
        self.assertEqual((self.root/'moved-away/README.md').read_bytes(),readme)

    def test_a_linked_or_replaced_leftover_is_never_adopted(self):
        self.interrupt();private=self.root/'.agentj-local';left=private/'features/f1';kept=self.root/'kept';shutil.copytree(left,kept)
        def folder_link():shutil.rmtree(left);left.symlink_to(kept,target_is_directory=True)
        def dangling():shutil.rmtree(left);left.symlink_to(self.root/'nowhere')
        def plain_file():shutil.rmtree(left);left.write_text('unknown')
        def file_link():(left/'record.json').unlink();(left/'record.json').symlink_to(kept/'record.json')
        def hard_link():(left/'record.json').unlink();os.link(kept/'record.json',left/'record.json')
        self.start('patient')
        for change in (folder_link,dangling,plain_file,file_link,hard_link):
            with self.subTest(change=change.__name__):
                change();self.refused_untouched('record_leftover_conflict','~/.agentj-local/features/f1','普通目录','移到')
                if left.is_symlink() or left.is_file():left.unlink()
                else:shutil.rmtree(left)
                shutil.copytree(kept,left)
        with self.subTest(change='whole features folder is a link'):
            (private/'features').rename(self.root/'real-features');(private/'features').symlink_to(self.root/'real-features',target_is_directory=True)
            self.refused_untouched('record_leftover_conflict','~/.agentj-local/features ','普通目录','移到')
            (private/'features').unlink();(self.root/'real-features').rename(private/'features')
        self.stop();self.start('leftover_swap');p,out=self.cli(self.value())
        self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'record_recovery_required')
        self.assertFalse((private/'MANIFEST.json').exists());self.assertEqual((left/'unknown.marker').read_text(),'keep unknown data')
        self.assertEqual((private/'moved-original/record.json').read_bytes(),(kept/'record.json').read_bytes())

    def test_a_damaged_manifest_is_kept_and_explained_before_any_card(self):
        self.interrupt();manifest=self.root/'.agentj-local/MANIFEST.json';(self.root/'cards.json').unlink();self.start('patient')
        for body in (b'{"schema":1,"patches":[],"fea',b'[]',b'\xff\xfe',b'{"schema":1,"patches":[],"features":[{"id":"x"}]}'):
            with self.subTest(body=body):
                manifest.write_bytes(body);manifest.chmod(0o600)
                self.refused_untouched('invalid_manifest','~/.agentj-local/MANIFEST.json','备份','重新登记')
        with self.subTest(body='link'):
            manifest.rename(self.root/'elsewhere.json');manifest.symlink_to(self.root/'elsewhere.json')
            self.refused_untouched('invalid_manifest','~/.agentj-local/MANIFEST.json','备份','重新登记')
        self.assertFalse((self.root/'cards.json').exists())

    def explained_manifest(self,change,error,*words):
        """Refused before any card, everything on disk kept, and one sentence saying which file, why and what next."""
        self.start();self.register();self.stop();(self.root/'cards.json').unlink()
        manifest=self.root/'.agentj-local/MANIFEST.json';change(manifest);mode=manifest.stat().st_mode
        self.start();self.refused_untouched(error,'~/.agentj-local/MANIFEST.json','重新登记',*words)
        self.assertEqual(manifest.stat().st_mode,mode);self.assertFalse((self.root/'cards.json').exists())
        return manifest

    def test_a_manifest_with_null_bytes_is_kept_and_explained(self):
        self.explained_manifest(lambda m:m.write_bytes(m.read_bytes()+b'\x00'),'binary_refused','空字节','备份')

    def test_a_manifest_others_can_write_is_kept_and_explained(self):
        manifest=self.explained_manifest(lambda m:m.chmod(0o664),'unsafe_file','0664','chmod 600')
        manifest.chmod(0o600);p,out=self.cli(self.value());self.assertEqual((p.returncode,out.get('id')),(0,'f2'),p.stdout)

    def test_a_hard_linked_manifest_is_kept_and_explained(self):
        self.explained_manifest(lambda m:os.link(m,self.root/'other-name.json'),'unsafe_file','2 个硬链接','副本')

    def test_a_full_manifest_is_told_apart_from_a_damaged_one(self):
        def fill(m):
            data=json.loads(m.read_text());data['features']=[{**data['features'][0],'id':'f'+str(i)} for i in range(1,101)]
            m.write_text(json.dumps(data))
        manifest=self.explained_manifest(fill,'manifest_full','没有损坏','100 条上限','备份')
        # The advice works: with one entry fewer and its folder moved away, recording succeeds again.
        data=json.loads(manifest.read_text());data['features'].pop(0);manifest.write_text(json.dumps(data))
        (self.root/'.agentj-local/features/f1').rename(self.root/'moved-f1')
        p,out=self.cli(self.value());self.assertEqual((p.returncode,out.get('id')),(0,'f1'),p.stdout)

    def test_a_stale_approval_or_lost_device_never_completes_a_leftover(self):
        self.interrupt();before=self.private_tree()
        for mode,error in (('stale_approval','context_changed'),('revoke','fresh_owner_uv_required'),('deny','fresh_owner_uv_required')):
            with self.subTest(mode=mode):
                self.start(mode);p,out=self.cli(self.value());self.stop()
                self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],error);self.assertEqual(self.private_tree(),before)

    def test_legacy_arbitrary_package_entry_is_not_relinked(self):
        self.start();v={'kind':'feature','source':str(self.root/'feature'),'entry':'agentj/passkey.py','description':'Legacy',
                       'validation':'Inspect','rollback':'Inspect'}
        p,out=self.cli(v);self.assertEqual(p.returncode,0,p.stdout+p.stderr);(self.root/'arm-relink').touch()
        p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'legacy_entry_not_relinkable')
        self.assertFalse((self.root/'install/agentj').exists())

    def reset_record(self):
        self.stop()
        for path in (self.root/'state',self.root/'.agentj-local'):
            if path.exists():shutil.rmtree(path)
        for leaf in ('cards.json','arm-relink'):
            if (self.root/leaf).exists():(self.root/leaf).unlink()
        (self.root/'feature/SKILL.md').write_text('---\nname: owner-tool\ndescription: Owner skill\n---\n# Owner tool\nInspect local text.\n')

    def test_denied_invalid_uv_native_ceiling_or_finished_execution_never_link(self):
        for mode in ('deny','no_uv','uv_bit_clear','unsigned','revoke','wrong_hash','timeout','workspace','read_only','unknown','drop_write','execution_done','changed_package','package_root_swap'):
            with self.subTest(mode=mode):
                self.reset_record()
                try:
                    self.start();self.register();self.stop();self.start(mode)
                    p,out=self.relink();self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                    self.assertFalse(os.path.lexists(self.root/'.agents/skills/owner-tool'))
                finally:self.stop()

    def test_source_rotation_registry_change_and_incomplete_scan_have_zero_link_effect(self):
        for mode in ('change_source','source_same_bytes_inode_swap','known_secret','incomplete','new_history'):
            with self.subTest(mode=mode):
                self.reset_record()
                try:
                    (self.root/'feature/run.py').write_text('value = "recorded_fixture_value_314159_local_only"\n')
                    self.start();self.register();self.stop();self.start(mode)
                    p,out=self.relink();self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                    self.assertFalse(os.path.lexists(self.root/'.agents/skills/owner-tool'))
                finally:self.stop()

    def test_plaza_active_history_publisher_and_corrupt_state_cannot_be_replaced(self):
        self.start();self.register()
        place=self.root/'state/plaza';place.mkdir(mode=0o700)
        for leaf,body in (('installed.json',{'items':[{'name':'different-package','target':str(self.root/'.agents/skills/owner-tool'),'certified':False}]}),
                          ('installed.json',{'items':[],'uninstalled':[{'name':'owner-tool','target':'/old/slot','certified':True,'status':'uninstalled'}]}),
                          ('publishers.json',{'items':{'owner-tool':{'fp':None}}}),('installed.json',{'items':'unknown'})):
            with self.subTest(leaf=leaf,body=body):
                path=place/leaf;path.write_text(json.dumps(body));path.chmod(0o600);before=path.read_bytes()
                p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertEqual(path.read_bytes(),before)
                self.assertFalse(os.path.lexists(self.root/'.agents/skills/owner-tool'));path.unlink()
        self.assertEqual(len(json.loads((self.root/'cards.json').read_text())),1)

    def test_current_skill_alias_and_unknown_slot_occupancy_refuse_before_card(self):
        self.start();self.register();target=self.root/'.agents/skills/owner-tool'
        other=self.root/'.agents/skills/other-tool';other.mkdir();(other/'SKILL.md').write_text('---\nname: other-tool\naliases: [owner-tool]\n---\nBody\n')
        p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'registered_skill_conflict');shutil.rmtree(other)
        target.write_text('unknown marker');p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertEqual(target.read_text(),'unknown marker');target.unlink()
        target.symlink_to(self.root/'work',target_is_directory=True);p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertTrue(target.is_symlink())
        self.assertEqual(len(json.loads((self.root/'cards.json').read_text())),1)

    def test_metadata_reserved_name_alias_and_changed_inventory_are_not_restored(self):
        self.start()
        for change in ({'skill_name':'agentj-manual'},{'harness':'claude'},{'entry_kind':'arbitrary'}):
            value=self.value();value.update(change);p,out=self.cli(value);self.assertNotEqual(p.returncode,0)
        (self.root/'feature/SKILL.md').write_text('---\nname: owner-tool\naliases: [agentj-manual]\n---\nBody\n')
        p,out=self.cli(self.value());self.assertNotEqual(p.returncode,0);self.assertFalse((self.root/'.agentj-local').exists())
        self.assertFalse((self.root/'cards.json').exists())

    def test_post_link_slot_swap_keeps_unknown_data_and_reports_recovery(self):
        self.start();self.register();self.stop();self.start('link_swap')
        p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'relink_recovery_required')
        target=self.root/'.agents/skills/owner-tool';self.assertEqual(target.read_text(),'unknown slot marker')
        self.assertTrue((target.parent/'retained-approved-link').is_symlink())
        self.assertEqual(len(list((self.root/'state').glob('local-relink-*.json'))),1)
        self.stop();target.rename(self.root/'retained-unknown-slot');(target.parent/'retained-approved-link').rename(self.root/'retained-approved-link')
        self.start('deny');p,out=self.relink();self.assertNotEqual(p.returncode,0)
        self.assertFalse(os.path.lexists(target),'old signed prepared journal must not authorize a retry')
        self.assertEqual((self.root/'retained-unknown-slot').read_text(),'unknown slot marker')
        self.assertEqual(len(list((self.root/'state').glob('local-relink-*.json'))),1)

    def test_same_byte_source_file_replacement_is_not_reapproved(self):
        self.start();self.register();path=self.root/'feature/run.py';raw=path.read_bytes()
        path.rename(self.root/'old-source');path.write_bytes(raw)
        p,out=self.relink();self.assertNotEqual(p.returncode,0);self.assertEqual(out['error'],'source_changed')
        self.assertFalse(os.path.lexists(self.root/'.agents/skills/owner-tool'))

    def test_slot_root_swap_and_unverified_cli_never_write_new_target(self):
        self.start();self.register();p,out=self.relink(tty=False);self.assertNotEqual(p.returncode,0)
        self.stop();self.start('slot_root_swap');p,out=self.relink();self.assertNotEqual(p.returncode,0)
        self.assertFalse(os.path.lexists(self.root/'feature/owner-tool'))
        self.assertFalse(os.path.lexists(self.root/'.agents/retained-skills/owner-tool'))

    def test_typed_record_rejects_source_symlink_hardlink_and_unsafe_directory(self):
        self.start();path=self.root/'feature/run.py';original=path.read_bytes()
        path.unlink();path.symlink_to(self.root/'baseline/example.py')
        p,out=self.cli(self.value());self.assertNotEqual(p.returncode,0);path.unlink()
        os.link(self.root/'baseline/example.py',path)
        p,out=self.cli(self.value());self.assertNotEqual(p.returncode,0);path.unlink();path.write_bytes(original)
        nested=self.root/'feature/subdir';nested.mkdir(mode=0o777);nested.chmod(0o777);(nested/'x.py').write_text('value = 1\n')
        p,out=self.cli(self.value());self.assertNotEqual(p.returncode,0)
        self.assertFalse((self.root/'.agentj-local').exists());self.assertFalse((self.root/'cards.json').exists())

# Inheritance above is for helper implementation only. Keep only the newly declared
# methods so unittest never reruns the previous task's PASS methods.
for _name in tuple(n for n in dir(BaseRecord) if n.startswith('test_')):
    setattr(Relink,_name,None)

del BaseRecord
if __name__=='__main__':unittest.main()
