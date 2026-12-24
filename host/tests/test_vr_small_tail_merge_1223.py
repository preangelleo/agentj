"""The main line's rule and the rule of PR #28/#67 for a folder without a manifest row, side by side in one workspace."""
import _hermetic  # noqa
import shutil
import unittest
import test_vr_local_record_residue_1223 as residue

class Both(residue.Residue):
    def test_a_false_report_moves_and_a_power_cut_completes_in_place(self):
        left=self.legacy();self.recovers(left);shutil.rmtree(self.root/'state')
        backups=sorted((self.private/'record-backups').iterdir())
        self.interrupt();slot=self.private/'features/f2';inode=slot.stat().st_ino;shutil.rmtree(self.root/'state')
        self.start();out=self.recorded();self.stop()
        self.assertEqual((out['id'],self.ids(),slot.stat().st_ino),('f2',['f1','f2'],inode))
        self.assertNotIn('residue_backups',out);self.assertEqual(sorted((self.private/'record-backups').iterdir()),backups)

    def test_a_manifest_others_can_write_is_named_with_both_explanations(self):
        self.start();self.register();self.stop();manifest=self.private/'MANIFEST.json';manifest.chmod(0o664)
        self.start();p,out=self.cli(self.value());self.stop()
        self.assertEqual((out['error'],out['path'],out['mode']),('unsafe_file',str(manifest),'0664'))
        self.assertIn('chmod 600',out['message']);self.assertTrue(out['fix'].startswith('chmod '))

for _name in tuple(n for n in dir(residue.Residue) if n.startswith('test_')):setattr(Both,_name,None)

if __name__=='__main__':unittest.main()
