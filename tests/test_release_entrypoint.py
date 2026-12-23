"""Isolated host simulation: no Docker daemon, network or production writes."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from copy import deepcopy

spec = importlib.util.spec_from_file_location('release', Path(__file__).resolve().parents[1] / 'deploy/release.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.calls = []
        old, new = 'sha256:' + 'a' * 64, 'sha256:' + 'b' * 64
        self.p = dict(schema=1, project='fixture', source_checkout=str(self.root/'src'), source_commit='c'*40,
                      old_image=old, new_image=new, loader_image='loader:pinned',
                      api_container='api', runtime_bundle=str(self.root/'runtime'),
                      current_compose=str(self.root/'current.json'), candidate_compose=str(self.root/'candidate.json'),
                      receipt_dir=str(self.root/'receipt'), static_root=str(self.root/'stage'),
                      webroot=str(self.root/'web'), lock_file=str(self.root/'lock'), health_attempts=1, health_interval=0)
        (self.root/'src').mkdir()
        (self.root/'runtime').write_bytes(b'private bundle')
        self.p['runtime_sha256'] = r.sha(self.root/'runtime')
        self.conf = {'name':'fixture', 'services':{'api':{'image':old,'environment':{'SECRET':'preserved'},'volumes':['data:/data:ro']},'loader':{'image':'loader:pinned'},'fuseki':{'image':'db:pinned'}},'volumes':{'data':{'name':'existing'}}}
        self.save_config('current_compose', self.conf)
        candidate = deepcopy(self.conf);candidate['services']['api']['image'] = new
        self.save_config('candidate_compose', candidate)
        (self.root/'web/assets').mkdir(parents=True)
        (self.root/'stage/assets').mkdir(parents=True)
        (self.root/'web/index.html').write_bytes(b'old page')
        (self.root/'web/assets/old.js').write_bytes(b'keep old')
        (self.root/'stage/index.html').write_bytes(b'new page')
        (self.root/'stage/assets/new.js').write_bytes(b'new asset')
        self.p['static']={name:{'kind':kind,'sha256':r.sha(self.root/'stage'/name),'before_sha256':r.sha(self.root/'web'/name) if (self.root/'web'/name).exists() else None} for name,kind in [('index.html','page'),('assets/new.js','asset')]}
        labels={'com.docker.compose.config-hash':self.config_hash(self.conf),'com.docker.compose.project':'fixture','com.docker.compose.project.config_files':self.p['current_compose']}
        self.api={'Id':'api-id','Image':old,'Config':{'Env':['SECRET=preserved'],'Labels':labels},'Mounts':[{'Source':'data','Destination':'/data','RW':False}],'State':{'Health':{'Status':'healthy'},'StartedAt':'original','Status':'running'}}
        self.db={'Id':'db-id','Image':'db:pinned','State':{'StartedAt':'unchanged','Status':'running'}}
        self.fail_health = False

    def config_hash(self, conf, no_deps=False):
        # Like Compose: the hash follows the service's settings, image included, and ignores the file's path.
        # Like Compose 2.27: a container started with --no-deps is stamped without depends_on.
        api=dict(conf['services']['api'])
        if no_deps:api.pop('depends_on',None)
        return r.hashlib.sha256(json.dumps(api,sort_keys=True).encode()).hexdigest()

    def save_config(self, key, value):
        path=Path(self.p[key]);path.write_text(json.dumps(value));path.chmod(0o600)
        self.p[key+'_sha256']=r.sha(path)

    def fake_run(self, args):
        self.calls.append(args)
        if args[0]=='git':
            return self.p['source_commit'] if 'rev-parse' in args else ''
        if args[:3]==['docker','image','inspect']:
            return json.dumps([{'Id':args[3],'Config':{'Labels':{'org.opencontainers.image.revision':self.p['source_commit'],'com.universalevidence.runtime-sha256':self.p['runtime_sha256']}}}])
        if args[:2]==['docker','ps']:return 'api-id\ndb-id\n'
        if args[:2]==['docker','inspect']:
            return json.dumps([self.db if args[2]=='db-id' else self.api])
        if args[:2]==['docker','compose']:
            path=Path(args[5]);conf=json.loads(path.read_text())
            if args[6:] == ['config','--hash','api']:return 'api '+self.config_hash(conf)
            if args[6]=='config':return json.dumps(conf)
            self.assertEqual(args[6:],['up','-d','--no-deps','--no-build','api'])
            self.api['Image']=conf['services']['api']['image']
            # Like Compose: a container whose settings are unchanged is left alone, path label included.
            if self.api['Config']['Labels']['com.docker.compose.config-hash']!=self.config_hash(conf,no_deps=True):
                self.api['Config']['Labels']['com.docker.compose.project.config_files']=args[5]
                self.api['Config']['Labels']['com.docker.compose.config-hash']=self.config_hash(conf,no_deps=True)
            self.api['State']['Health']['Status']='unhealthy' if self.fail_health and self.api['Image']==self.p['new_image'] else 'healthy'
            return ''
        raise AssertionError(args)

    def release(self, apply=True):return r.Release(self.p, self.fake_run).execute(apply)
    def assert_no_activation(self):self.assertFalse(any('up' in c for c in self.calls))

    def test_dry_run(self):
        self.assertEqual(self.release(False)['status'],'validated');self.assert_no_activation()
        self.assertFalse(Path(self.p['receipt_dir']).exists())

    def test_success_preserves_data_and_publishes_assets_first(self):
        writes=[];atomic=r.atomic_bytes
        def capture(data,path,mode=0o644):
            if Path(path).is_relative_to(self.root/'web'):writes.append(str(Path(path).relative_to(self.root/'web')))
            return atomic(data,path,mode)
        with patch.object(r,'atomic_bytes',side_effect=capture):self.assertEqual(self.release()['status'],'deployed')
        self.assertEqual(writes,['assets/new.js','index.html'])
        self.assertEqual((self.root/'web/assets/old.js').read_bytes(),b'keep old')
        self.assertEqual(self.db['State']['StartedAt'],'unchanged')
        self.assertEqual((self.root/'receipt/compose.rollback.json').stat().st_mode & 0o777,0o600)

    def test_wrong_baseline(self):
        self.api['Image']='different'
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def with_dependencies(self):
        # Production's shape: the API declares depends_on and was started with --no-deps.
        self.conf['services']['api']['depends_on']={'fuseki':{'condition':'service_healthy','required':True}}
        self.save_config('current_compose', self.conf)
        candidate=deepcopy(self.conf);candidate['services']['api']['image']=self.p['new_image']
        self.save_config('candidate_compose', candidate)
        self.api['Config']['Labels']['com.docker.compose.config-hash']=self.config_hash(self.conf,no_deps=True)

    def test_api_with_dependencies_started_without_them_is_the_baseline(self):
        self.with_dependencies()
        self.assertNotEqual(self.config_hash(self.conf),self.config_hash(self.conf,no_deps=True))
        self.assertEqual(self.release()['status'],'deployed')
        self.assertEqual(self.api['Image'],self.p['new_image'])

    def test_drift_is_still_refused_when_the_api_has_dependencies(self):
        self.with_dependencies()
        self.api['Config']['Labels']['com.docker.compose.config-hash']='other'
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def test_running_configuration_drift(self):
        self.api['Config']['Labels']['com.docker.compose.config-hash']='other'
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def test_missing_bundle(self):
        self.p['runtime_bundle']=str(self.root/'missing')
        with self.assertRaises(OSError):self.release()
        self.assert_no_activation()

    def test_config_drift(self):
        c=json.loads(Path(self.p['candidate_compose']).read_text());c['services']['api']['environment']['SECRET']='changed'
        self.save_config('candidate_compose',c)
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def test_lock_contention(self):
        with r.lock(self.p['lock_file']):
            with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def test_static_baseline_drift(self):
        (self.root/'web/index.html').write_bytes(b'concurrent edit')
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def test_image_provenance(self):
        original=self.fake_run
        def wrong(args):
            if args[:3]==['docker','image','inspect']:return json.dumps([{'Id':self.p['new_image'],'Config':{'Labels':{}}}])
            return original(args)
        with self.assertRaises(r.ReleaseError):r.Release(self.p,wrong).execute(True)
        self.assert_no_activation()

    def test_health_failure_rolls_back(self):
        self.fail_health=True
        with self.assertRaises(r.ReleaseError):self.release()
        self.assertEqual(self.api['Image'],self.p['old_image'])
        self.assertEqual(json.loads((self.root/'receipt/receipt.json').read_text())['status'],'rolled_back')
        self.assertEqual((self.root/'web/index.html').read_bytes(),b'old page')

    def test_partial_publication_failure_rolls_back(self):
        atomic=r.atomic_bytes;failed=False
        def fail(data,path,mode=0o644):
            nonlocal failed
            atomic(data,path,mode)
            if Path(path)==self.root/'web/index.html' and not failed:
                failed=True;raise OSError('simulated disk failure after page replacement')
        with patch.object(r,'atomic_bytes',side_effect=fail):
            with self.assertRaises(r.ReleaseError):self.release()
        self.assertEqual((self.root/'web/index.html').read_bytes(),b'old page')
        self.assertTrue((self.root/'web/assets/new.js').exists())
        self.assertEqual(self.api['Image'],self.p['old_image'])

    def test_failed_rollback_is_reported(self):
        self.fail_health=True
        original=self.fake_run
        def fail_rollback(args):
            if 'up' in args and str(args[5]).endswith('compose.rollback.json'):
                raise r.ReleaseError('simulated rollback failure')
            return original(args)
        with self.assertRaises(r.ReleaseError):r.Release(self.p,fail_rollback).execute(True)
        receipt=json.loads((self.root/'receipt/receipt.json').read_text())
        self.assertEqual(receipt['status'],'rollback_failed')
        self.assertTrue(receipt['failures'])

    def test_api_environment_drift_rolls_back(self):
        original=self.fake_run
        def mutate(args):
            result=original(args)
            if 'up' in args:
                self.api['Config']['Env']=['SECRET=changed'] if self.api['Image']==self.p['new_image'] else ['SECRET=preserved']
            return result
        with self.assertRaises(r.ReleaseError):r.Release(self.p,mutate).execute(True)
        self.assertEqual(self.api['Image'],self.p['old_image'])
        self.assertEqual(self.api['Config']['Env'],['SECRET=preserved'])

    def test_new_page_removed_on_failure(self):
        (self.root/'stage/new.html').write_bytes(b'new page')
        self.p['static']['new.html']={'kind':'page','sha256':r.sha(self.root/'stage/new.html'),'before_sha256':None}
        atomic=r.atomic_bytes;failed=False
        def fail(data,path,mode=0o644):
            nonlocal failed
            atomic(data,path,mode)
            if Path(path)==self.root/'web/new.html' and not failed:
                failed=True;raise OSError('simulated post-write failure')
        with patch.object(r,'atomic_bytes',side_effect=fail):
            with self.assertRaises(r.ReleaseError):self.release()
        self.assertFalse((self.root/'web/new.html').exists())
        self.assertEqual((self.root/'web/index.html').read_bytes(),b'old page')

    def test_path_traversal_and_symlinks(self):
        for name in ('../escape','/absolute'):
            with self.assertRaises(r.ReleaseError):r.child(self.root,name)
        (self.root/'link').symlink_to(self.root/'stage')
        with self.assertRaises(r.ReleaseError):r.child(self.root,'link/index.html')

    def test_existing_asset_cannot_be_overwritten(self):
        (self.root/'web/assets/new.js').write_bytes(b'old asset')
        self.p['static']['assets/new.js']['before_sha256']=r.sha(self.root/'web/assets/new.js')
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()


    # Current-release link and status.

    def with_link(self, previous=True):
        self.p['current_link']=str(self.root/'current')
        if previous:
            (self.root/'earlier').mkdir();(self.root/'earlier/receipt.json').write_text('{}')
            (self.root/'current').symlink_to(self.root/'earlier')

    def compose_paths(self):return [Path(c[5]) for c in self.calls if c[:2]==['docker','compose']]
    def saved_plan(self):return json.loads((self.root/'receipt/plan.json').read_text())
    def read_receipt(self,name='receipt.json'):return json.loads((self.root/'receipt'/name).read_text())

    def test_no_link_field_creates_no_link(self):
        self.release()
        self.assertFalse((self.root/'current').exists())
        self.assertNotIn('current_link',self.read_receipt())

    def test_link_moves_last_and_records_previous(self):
        self.with_link();seen=[];move=r.move_link
        def capture(path,target):
            seen.append((self.api['Image'],(self.root/'web/index.html').read_bytes()));move(path,target)
        with patch.object(r,'move_link',side_effect=capture):self.release()
        self.assertEqual(seen,[(self.p['new_image'],b'new page')])
        self.assertEqual(Path(r.read_link(self.p['current_link'])),self.root/'receipt')
        receipt=self.read_receipt()
        self.assertEqual((receipt['current_link'],receipt['previous_release']),('moved',str(self.root/'earlier')))

    def test_link_created_when_absent(self):
        self.with_link(previous=False);self.release()
        self.assertTrue((self.root/'current').is_symlink())
        self.assertIsNone(self.read_receipt()['previous_release'])

    def test_link_path_that_is_not_a_link_is_rejected(self):
        self.with_link(previous=False);(self.root/'current').mkdir()
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation();self.assertTrue((self.root/'current').is_dir())

    def test_dry_run_and_failed_release_leave_link_alone(self):
        self.with_link()
        self.release(False)
        self.assertEqual(Path(r.read_link(self.p['current_link'])),self.root/'earlier')
        self.fail_health=True
        with self.assertRaises(r.ReleaseError):self.release()
        self.assertEqual(Path(r.read_link(self.p['current_link'])),self.root/'earlier')

    def test_failed_link_move_keeps_the_release(self):
        self.with_link()
        with patch.object(r,'move_link',side_effect=OSError('simulated')):self.assertEqual(self.release()['status'],'deployed')
        self.assertEqual(self.api['Image'],self.p['new_image'])
        self.assertEqual(self.read_receipt()['current_link'],'not_moved')

    def test_compose_is_never_opened_through_a_link(self):
        self.with_link();(self.root/'real').mkdir();(self.root/'alias').symlink_to(self.root/'real')
        self.p['receipt_dir']=str(self.root/'alias/receipt');self.release()
        used=[p for p in self.compose_paths() if 'receipt' in p.parts]
        self.assertTrue(used)
        for path in self.compose_paths():
            self.assertEqual(path,path.resolve())
            self.assertNotIn('current',path.parts);self.assertNotIn('alias',path.parts)
        self.assertEqual(self.api['Config']['Labels']['com.docker.compose.project.config_files'],str(self.root/'real/receipt/compose.production.json'))
        self.assertEqual(Path(r.read_link(self.p['current_link'])),self.root/'real/receipt')

    def test_status_agrees_after_release_and_changes_nothing(self):
        self.with_link();self.release();self.calls.clear()
        out=r.Release(self.saved_plan(),self.fake_run).status()
        self.assertTrue(out['link_matches_running']);self.assertTrue(out['running_matches_its_compose'])
        self.assertEqual(out['running_compose'],str(self.root/'receipt/compose.production.json'))
        self.assert_no_activation()

    def test_status_reports_stale_link(self):
        self.with_link();self.release()
        self.api['Image']='sha256:'+'d'*64  # Someone activated another image by hand.
        self.assertFalse(r.Release(self.saved_plan(),self.fake_run).status()['link_matches_running'])

    def test_status_after_automatic_switch_back(self):
        self.with_link();self.fail_health=True
        with self.assertRaises(r.ReleaseError):self.release()
        out=r.Release(self.p,self.fake_run).status()
        self.assertFalse(out['link_matches_running'])  # 'earlier' holds no deployed receipt in this fixture.
        self.assertEqual(out['running_compose'],str(self.root/'receipt/compose.rollback.json'))
        self.assertEqual(out['current_release'],str(self.root/'earlier'))

    def test_status_without_link(self):
        self.release();out=r.Release(self.saved_plan(),self.fake_run).status()
        self.assertNotIn('link_matches_running',out);self.assertEqual(out['running_image'],self.p['new_image'])

    def test_going_back_with_a_new_plan_as_documented(self):
        # RELEASE_BUILD.md, "Switching a completed release back". The test double answers every image
        # inspect with matching labels, so the label limit described there is not exercised here.
        self.with_link();self.release()
        first=self.root/'receipt';status=r.Release(self.saved_plan(),self.fake_run).status()
        self.assertEqual(status['running_compose'],str(first/'compose.production.json'))
        back=dict(self.saved_plan(),old_image=self.p['new_image'],new_image=self.p['old_image'],
                  current_compose=status['running_compose'],candidate_compose=str(first/'compose.rollback.json'),
                  receipt_dir=str(self.root/'receipt-back'),static_root=str(first/'before'))
        for key in ('current_compose','candidate_compose'):back[key+'_sha256']=r.sha(back[key])
        back['static']={'index.html':{'kind':'page','sha256':r.sha(first/'before/index.html'),'before_sha256':r.sha(self.root/'web/index.html')}}
        self.assertEqual(r.Release(back,self.fake_run).execute(True)['status'],'deployed')
        self.assertEqual(self.api['Image'],self.p['old_image'])
        self.assertEqual((self.root/'web/index.html').read_bytes(),b'old page')
        self.assertEqual((self.root/'web/assets/new.js').read_bytes(),b'new asset')  # Assets are retained.
        self.assertEqual(Path(r.read_link(self.p['current_link'])),self.root/'receipt-back')
        receipt=json.loads((self.root/'receipt-back/receipt.json').read_text())
        self.assertEqual(receipt['previous_release'],str(first))
        out=r.Release(back,self.fake_run).status()
        self.assertTrue(out['link_matches_running']);self.assertTrue(out['link_release_files_live'])

    def test_receipt_exists_before_the_link_moves(self):
        self.with_link();seen=[]
        def capture(path,target):
            seen.append(json.loads((Path(target)/'receipt.json').read_text()));raise OSError('simulated')
        with patch.object(r,'move_link',side_effect=capture):self.release()
        self.assertEqual((seen[0]['status'],seen[0]['current_link']),('deployed','pending'))

    def test_receipt_directory_that_is_a_link_is_rejected(self):
        (self.root/'real').mkdir();(self.root/'receipt').symlink_to(self.root/'real/missing')
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation();self.assertFalse((self.root/'real/missing').exists())

    def test_link_inside_published_or_source_directories_is_rejected(self):
        for where in ('web','stage','src'):
            self.p['current_link']=str(self.root/where/'current')
            with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation()

    def test_status_reports_a_path_that_is_not_a_link(self):
        self.with_link(previous=False);(self.root/'current').mkdir()
        out=r.Release(self.p,self.fake_run).status()
        self.assertEqual((out['current_link_problem'],out['link_matches_running']),('not a link',False))

    def test_status_survives_a_container_without_labels(self):
        self.with_link();self.api['Config']['Labels']=None
        out=r.Release(self.p,self.fake_run).status()
        self.assertIsNone(out['running_compose']);self.assertFalse(out['link_matches_running'])

    def test_status_reports_when_released_files_were_replaced(self):
        self.with_link();self.release()
        status=lambda:r.Release(self.saved_plan(),self.fake_run).status()
        self.assertTrue(status()['link_release_files_live'])
        (self.root/'web/index.html').write_bytes(b'a later page')
        out=status();self.assertFalse(out['link_release_files_live']);self.assertTrue(out['link_matches_running'])

    def test_status_takes_no_lock_and_writes_nothing(self):
        self.with_link();self.release()
        before={q:q.stat().st_mtime_ns for q in self.root.rglob('*')}
        with r.lock(self.p['lock_file']):r.Release(self.saved_plan(),self.fake_run).status()
        self.assertEqual(before,{q:q.stat().st_mtime_ns for q in self.root.rglob('*')})



    def test_receipt_directory_link_with_trailing_slash_is_rejected(self):
        (self.root/'real').mkdir();(self.root/'rlink').symlink_to(self.root/'real/missing')
        self.p['receipt_dir']=str(self.root/'rlink')+'/'
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation();self.assertFalse((self.root/'real/missing').exists())

    def test_receipt_directory_link_reached_through_dot_dot_is_rejected(self):
        (self.root/'deep/sub').mkdir(parents=True);(self.root/'lnk').symlink_to(self.root/'deep/sub')
        (self.root/'elsewhere').mkdir();(self.root/'deep/rlink').symlink_to(self.root/'elsewhere/missing')
        self.p['receipt_dir']=str(self.root/'lnk')+'/../rlink'
        with self.assertRaises(r.ReleaseError):self.release()
        self.assert_no_activation();self.assertFalse((self.root/'elsewhere/missing').exists())

    def test_move_link_leaves_other_files_alone(self):
        link=self.root/'current';(self.root/'a').mkdir()
        with patch.object(r.os,'urandom',return_value=b'\0'*8):
            stray=Path(str(link)+'.new-'+'00'*8);stray.write_text('keep')
            with self.assertRaises(OSError):r.move_link(str(link),self.root/'a')
        self.assertEqual(stray.read_text(),'keep');self.assertFalse(link.exists())
        r.move_link(str(link),self.root/'a')
        self.assertEqual(sorted(x.name for x in self.root.glob('current.new-*')),['current.new-'+'00'*8]);self.assertTrue(link.is_symlink())

    def test_read_link_follows_a_relative_link_under_a_linked_parent(self):
        (self.root/'data/srv').mkdir(parents=True);(self.root/'data/rel/r1').mkdir(parents=True)
        (self.root/'srv').symlink_to(self.root/'data/srv');(self.root/'data/srv/current').symlink_to('../rel/r1')
        self.assertEqual(r.read_link(str(self.root/'srv/current')),str((self.root/'data/rel/r1').resolve()))

    def test_status_survives_hand_edited_release_files(self):
        self.with_link(previous=False);self.release();receipt=Path(self.p['receipt_dir'])
        (receipt/'receipt.json').write_text('[]');(receipt/'plan.json').write_text(json.dumps({'webroot':self.p['webroot'],'static':[]}))
        out=r.Release(self.p,self.fake_run).status()
        self.assertEqual((out['link_matches_running'],out['link_release_files_live']),(False,None))
        (receipt/'plan.json').write_text(json.dumps({'webroot':self.p['webroot'],'static':{}}))
        self.assertIsNone(r.Release(self.p,self.fake_run).status()['link_release_files_live'])
        self.p['current_link']=5
        self.assertEqual(r.Release(self.p,self.fake_run).status()['current_link_problem'],'not a link')

    def test_status_survives_deeply_nested_release_files(self):
        self.with_link(previous=False);self.release();receipt=Path(self.p['receipt_dir']);deep='['*200000+']'*200000
        (receipt/'receipt.json').write_text(deep)
        out=r.Release(self.p,self.fake_run).status()
        self.assertEqual((out['link_matches_running'],out['link_release_files_live']),(False,True))
        (receipt/'plan.json').write_text(deep)
        self.assertIsNone(r.Release(self.p,self.fake_run).status()['link_release_files_live'])

if __name__=='__main__':unittest.main()
