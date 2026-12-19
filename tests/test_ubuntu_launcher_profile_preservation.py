"""Isolated shell-contract tests; mocked conda is not an installation qualification."""
import os,shutil,subprocess,tempfile,unittest
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]
class LauncherProfilePreservation(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(prefix='launcher 検証 ');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.repo=self.root/'source tree';(self.repo/'scripts').mkdir(parents=True);(self.repo/'assets/app_icon').mkdir(parents=True)
  for name in ('install_ubuntu_launcher.sh','uninstall_ubuntu_launcher.sh','launch_split_probe_designer_linux.sh'):shutil.copyfile(SOURCE/'scripts'/name,self.repo/'scripts'/name)
  shutil.copyfile(SOURCE/'environment-ubuntu-x86_64.yml',self.repo/'environment-ubuntu-x86_64.yml')
  (self.repo/'scripts/launch_app.py').write_text('# fixture')
  (self.repo/'assets/app_icon/split_probe_designer_icon.png').write_bytes(b'fixture')
  fake=self.root/'fake-conda';fake.write_text('#!/usr/bin/python3\nimport pathlib,sys\na=sys.argv[sys.argv.index("-c")+2:]\nfor p in a[1::2]:\n q=pathlib.Path(p);q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(b"fake-png")\n');fake.chmod(0o755)
  fakebin=self.root/'fakebin';fakebin.mkdir();uname=fakebin/'uname';uname.write_text('#!/bin/sh\n[ "$1" = "-s" ] && echo Linux || /usr/bin/uname "$@"\n');uname.chmod(0o755)
  (self.repo/'scripts/ensure_runtime_environment.sh').write_text('#!/bin/bash\necho CONDA_EXECUTABLE="'+str(fake)+'"\nexit 0\n')
  self.home=self.root/'home';self.data=self.root/'XDG data';self.home.mkdir();self.data.mkdir();self.env=dict(os.environ,HOME=str(self.home),XDG_DATA_HOME=str(self.data),PATH=str(fakebin)+':/usr/bin:/bin')
  self.profile=self.data/'split-probe-designer';(self.profile/'home/history').mkdir(parents=True);self.marker=self.profile/'home/history/synthetic-marker';self.marker.write_bytes(b'preserve')
 def cmd(self,name):return subprocess.run(['bash',str(self.repo/'scripts'/name),'--yes','--non-interactive'] if name.startswith('install_') else ['bash',str(self.repo/'scripts'/name)],env=self.env,text=True,capture_output=True,timeout=30)
 def test_install_reinstall_uninstall_preserve_colocated_profile(self):
  for _ in range(2):
   r=self.cmd('install_ubuntu_launcher.sh');self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertEqual(self.marker.read_bytes(),b'preserve')
  self.assertTrue((self.profile/'launch_split_probe_designer_linux.sh').is_file())
  r=self.cmd('uninstall_ubuntu_launcher.sh');self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertEqual(self.marker.read_bytes(),b'preserve');self.assertFalse((self.profile/'launch_split_probe_designer_linux.sh').exists())
 def test_placement_failure_is_not_reported_as_success(self):
  blocker=self.data/'icons/hicolor/512x512/apps';blocker.parent.mkdir(parents=True);blocker.write_text('not a directory')
  r=self.cmd('install_ubuntu_launcher.sh');self.assertNotEqual(r.returncode,0);self.assertIn('FAIL:',r.stderr);self.assertEqual(self.marker.read_bytes(),b'preserve')
 def test_mid_deployment_failure_restores_every_owned_file(self):
  first=self.cmd('install_ubuntu_launcher.sh');self.assertEqual(first.returncode,0,first.stdout+first.stderr)
  launcher=self.profile/'launch_split_probe_designer_linux.sh';repo_root=self.profile/'repo_root.txt';env_name=self.profile/'env_name.txt';desktop=self.data/'applications/split-probe-designer.desktop';icons=[self.data/f'icons/hicolor/{size}x{size}/apps/split-probe-designer.png' for size in (512,256,128,64)]
  owned=[launcher,repo_root,env_name,desktop,*icons]
  for index,path in enumerate(owned):path.write_bytes(f'old-{index}'.encode())
  fake_mv=self.root/'fakebin/mv';fake_mv.write_text('#!/bin/sh\ncase "$*" in *"/256x256/apps/split-probe-designer.png") exit 73;; esac\nexec /bin/mv "$@"\n');fake_mv.chmod(0o755)
  failed=self.cmd('install_ubuntu_launcher.sh');self.assertNotEqual(failed.returncode,0);self.assertIn('rolling back',failed.stderr)
  for index,path in enumerate(owned):self.assertEqual(path.read_bytes(),f'old-{index}'.encode(),path)
  self.assertEqual(self.marker.read_bytes(),b'preserve')
 def test_symlinked_profile_is_refused(self):
  shutil.rmtree(self.profile);outside=self.root/'elsewhere';outside.mkdir();(outside/'marker').write_text('keep');self.profile.symlink_to(outside,target_is_directory=True)
  r=self.cmd('install_ubuntu_launcher.sh');self.assertNotEqual(r.returncode,0);self.assertEqual((outside/'marker').read_text(),'keep')
if __name__=='__main__':unittest.main()
